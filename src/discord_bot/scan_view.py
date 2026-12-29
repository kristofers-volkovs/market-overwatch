"""The /workers messages: a page of scans, each with a button for its errors."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from functools import partial
from typing import Any, Protocol

import discord

from src.app import ErrorService, ScanKind, ScanPage, ScanStatus, ScanSummary
from src.discord_bot.box_view import (
    BoxItem,
    BoxView,
    page_line,
    paging_buttons,
    text_only_view,
)
from src.discord_bot.callback_button import CallbackButton
from src.discord_bot.error_view import ErrorListView
from src.discord_bot.formatting import timestamp_text
from src.discord_bot.target_text import target_lines

REFRESH_LABEL = "Refresh"
KIND_NAMES = {
    ScanKind.SHALLOW: "Shallow scan",
    ScanKind.DEEP: "Deep scan",
    ScanKind.MANUAL: "/scrape",
}
# The texts of the others say what they are doing instead.
ENDED_STATUS_NAMES = {
    ScanStatus.FINISHED: "finished",
    ScanStatus.PARTIAL: "stopped early",
    ScanStatus.FAILED: "failed",
    ScanStatus.INTERRUPTED: "interrupted",
}


class LoadPage(Protocol):
    def __call__(self, *, page_number: int) -> Awaitable[ScanPage]: ...


@dataclass(frozen=True, slots=True, kw_only=True)
class ScanListing:
    """Which scans a message lists."""

    heading: str
    empty_message: str
    load_page: LoadPage
    has_refresh: bool
    switch: ListingSwitch | None = None


@dataclass(frozen=True, slots=True, kw_only=True)
class ListingSwitch:
    """A button that shows another listing in the same message."""

    label: str
    other_listing: Callable[[], ScanListing]


def duration_text(seconds: float) -> str:
    """`45s`, `4m 12s` or `1h 4m`."""
    minutes, seconds_left = divmod(round(seconds), 60)
    hours, minutes_left = divmod(minutes, 60)
    if hours:
        return f"{hours}h {minutes_left}m"
    return f"{minutes}m {seconds_left}s" if minutes else f"{seconds_left}s"


def progress_line(*, scan: ScanSummary) -> str:
    """Kind, then for how long it has been doing what, or how and when it ended."""
    parts = [f"**{KIND_NAMES[scan.kind]}**"]
    stats = scan.stats
    if scan.finished_at is None:
        parts.append(stats.activity)
        if scan.status is ScanStatus.RUNNING:
            parts.append(duration_text(stats.elapsed_seconds))
        return " · ".join(parts)
    status_name = ENDED_STATUS_NAMES[scan.status]
    # Only a scan that did not get to its end still has an activity.
    parts.append(f"{status_name} ({stats.activity})" if stats.activity else status_name)
    parts.append(timestamp_text(scan.finished_at))
    if stats.elapsed_seconds:
        parts.append(f"took {duration_text(stats.elapsed_seconds)}")
    return " · ".join(parts)


def counts_line(*, scan: ScanSummary) -> str:
    stats = scan.stats
    # Rows written before chunk 5 have no page count.
    pages = f"Pages {stats.pages_read}/{stats.page_count or stats.pages_read}"
    if scan.kind is ScanKind.MANUAL:
        # It stores nothing, so nothing is new or seen.
        return f"-# {pages} · Ads {stats.details_fetched}"
    return (
        f"-# {pages} · New {stats.new_products} · Seen {stats.seen_products}"
        f" · Snapshots {stats.snapshots_written}"
    )


def scan_text(*, scan: ScanSummary) -> str:
    lines = [*target_lines(target=scan.target), progress_line(scan=scan)]
    # Before the first page there is nothing to count.
    if scan.stats.pages_read:
        lines.append(counts_line(scan=scan))
    return "\n".join(lines)


def errors_label(*, error_count: int) -> str:
    return "1 error" if error_count == 1 else f"{error_count} errors"


class ScanListView(BoxView):
    """Ephemeral list of scans; a button opens the errors of the scan it stands under."""

    def __init__(
        self, *, listing: ScanListing, page: ScanPage, error_service: ErrorService
    ) -> None:
        items: list[BoxItem] = [discord.ui.TextDisplay(listing.heading)]
        for scan in page.scans:
            items += [
                discord.ui.Separator(),
                discord.ui.TextDisplay(scan_text(scan=scan)),
            ]
            if scan.stats.error_count:
                items.append(self.__errors_button(scan=scan))
        if not page.scans:
            items.append(discord.ui.TextDisplay(listing.empty_message))
        buttons = paging_buttons(
            page_number=page.page_number,
            page_count=page.page_count,
            show_page=partial(self.__show_page, listing=listing),
        )
        if listing.has_refresh:
            refresh = partial(
                self.__show_page, listing=listing, page_number=page.page_number
            )
            buttons.append(CallbackButton(label=REFRESH_LABEL, on_click=refresh))
        if listing.switch is not None:
            show_other = partial(
                self.__show_other_listing, other_listing=listing.switch.other_listing
            )
            buttons.append(
                CallbackButton(label=listing.switch.label, on_click=show_other)
            )
        if buttons:
            items += [
                discord.ui.Separator(),
                *page_line(page_number=page.page_number, page_count=page.page_count),
                discord.ui.ActionRow(*buttons),
            ]
        super().__init__(items=items, error_service=error_service)

    def __errors_button(self, *, scan: ScanSummary) -> discord.ui.ActionRow[Any]:
        return discord.ui.ActionRow(
            CallbackButton(
                label=errors_label(error_count=scan.stats.error_count),
                on_click=partial(self.__send_errors, scan_id=scan.scan_id),
            )
        )

    async def __show_other_listing(
        self,
        *,
        interaction: discord.Interaction[discord.Client],
        other_listing: Callable[[], ScanListing],
    ) -> None:
        await self.__show_page(
            interaction=interaction, listing=other_listing(), page_number=1
        )

    async def __show_page(
        self,
        *,
        interaction: discord.Interaction[discord.Client],
        listing: ScanListing,
        page_number: int,
    ) -> None:
        page = await listing.load_page(page_number=page_number)
        # An empty list keeps its switch, or the choice could not be taken back.
        view = (
            ScanListView(listing=listing, page=page, error_service=self._error_service)
            if page.scans or listing.switch is not None
            else text_only_view(listing.empty_message)
        )
        await self.replace_with(interaction=interaction, view=view)

    async def __send_errors(
        self, *, interaction: discord.Interaction[discord.Client], scan_id: int
    ) -> None:
        """In a message of its own, so that this one stays above it."""
        page = await self._error_service.list_for_scan(scan_id=scan_id, page_number=1)
        await interaction.response.send_message(
            view=ErrorListView(page=page, error_service=self._error_service),
            ephemeral=True,
        )
