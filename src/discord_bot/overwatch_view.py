"""The /overwatch list message: one page of targets with CSV, Scan and Remove buttons."""

import io
from collections.abc import Awaitable
from typing import Protocol

import discord

from src.app import (
    OverwatchService,
    OverwatchTargetPage,
    OverwatchTargetSummary,
    ScanAlreadyQueuedError,
    TargetNotFoundError,
)
from src.configs import handle_error
from src.discord_bot.filter_view import CallbackButton, OnClick
from src.discord_bot.formatting import (
    UNEXPECTED_ERROR_MESSAGE,
    link_without_preview,
    search_and_filter_parts,
    shorten,
)
from src.discord_bot.permissions import (
    missing_permissions_reply,
    missing_posting_permissions,
)

LIST_VIEW_TIMEOUT_SECONDS = 900.0
# Five targets of two lines each stay under Discord's 2000 characters with these caps.
MAX_LIST_URL_LENGTH = 120
MAX_LIST_SEARCH_LENGTH = 50
MAX_LIST_FILTERS_LENGTH = 80
EMPTY_LIST_MESSAGE = "No overwatch targets. Add one with /overwatch add."
TARGET_REMOVED_MESSAGE = "That target was removed."
CSV_ROW = 0
SCAN_ROW = 1
REMOVE_ROW = 2
PAGING_ROW = 3


class TargetAction(Protocol):
    def __call__(
        self,
        *,
        interaction: discord.Interaction[discord.Client],
        target: OverwatchTargetSummary,
    ) -> Awaitable[None]: ...


def target_lines(*, target: OverwatchTargetSummary) -> str:
    """The target's two lines: what it watches, then its filters, last scan and products."""
    first_line = (
        f"{target.number}. {target.product_type} · {target.product_category}"
        f" · <{shorten(text=target.target_url, limit=MAX_LIST_URL_LENGTH)}>"
    )
    if target.search:
        first_line += (
            f" · search {shorten(text=target.search, limit=MAX_LIST_SEARCH_LENGTH)}"
        )
    filters = (
        "filters "
        + shorten(text=", ".join(target.filter_lines), limit=MAX_LIST_FILTERS_LENGTH)
        if target.filter_lines
        else "no filters"
    )
    # Discord shows <t:UNIX:f> in the reader's own time zone.
    last_scan = (
        f"<t:{int(target.last_scan_at.timestamp())}:f>"
        if target.last_scan_at is not None
        else "never"
    )
    return (
        f"{first_line}\n   {filters} · last scan {last_scan}"
        f" · products {target.product_count}"
    )


def target_parts(*, target: OverwatchTargetSummary) -> str:
    return ", ".join(
        [
            link_without_preview(url=target.target_url),
            *search_and_filter_parts(
                search=target.search, filter_lines=target.filter_lines
            ),
        ]
    )


class OverwatchListView(discord.ui.View):
    """Ephemeral list of targets; buttons act on the target ids the shown page holds."""

    def __init__(
        self, *, overwatch_service: OverwatchService, page: OverwatchTargetPage
    ) -> None:
        super().__init__(timeout=LIST_VIEW_TIMEOUT_SECONDS)
        self.__overwatch_service = overwatch_service
        self.__page = page
        self.__show_list(page=page)

    def render(self) -> str:
        heading = f"Overwatch targets, page {self.__page.page}/{self.__page.page_count}"
        return "\n".join(
            [heading, *(target_lines(target=target) for target in self.__page.targets)]
        )

    def __show_list(self, *, page: OverwatchTargetPage) -> None:
        self.__page = page
        self.clear_items()
        for action, label, row in (
            (self.__send_csv, "CSV", CSV_ROW),
            (self.__request_scan, "Scan", SCAN_ROW),
            (self.__ask_to_remove, "Remove", REMOVE_ROW),
        ):
            for target in page.targets:
                self.add_item(
                    CallbackButton(
                        label=f"{label} {target.number}",
                        on_click=bind_target(action=action, target=target),
                        row=row,
                    )
                )
        previous_button = CallbackButton(
            label="◀ Prev", on_click=self.__previous_page, row=PAGING_ROW
        )
        previous_button.disabled = page.page <= 1
        next_button = CallbackButton(
            label="Next ▶", on_click=self.__next_page, row=PAGING_ROW
        )
        next_button.disabled = page.page >= page.page_count
        self.add_item(previous_button)
        self.add_item(next_button)

    async def __previous_page(
        self, *, interaction: discord.Interaction[discord.Client]
    ) -> None:
        await self.__redraw_list(interaction=interaction, page=self.__page.page - 1)

    async def __next_page(
        self, *, interaction: discord.Interaction[discord.Client]
    ) -> None:
        await self.__redraw_list(interaction=interaction, page=self.__page.page + 1)

    async def __redraw_list(
        self, *, interaction: discord.Interaction[discord.Client], page: int
    ) -> bool:
        """Ask for the page again and show it; False when that failed and was answered."""
        try:
            listed = await self.__overwatch_service.list_targets(page=page)
        except Exception as exc:
            handle_error(exc)
            await interaction.response.send_message(
                UNEXPECTED_ERROR_MESSAGE, ephemeral=True
            )
            return False
        if not listed.targets:
            self.stop()
            await interaction.response.edit_message(
                content=EMPTY_LIST_MESSAGE, view=None
            )
            return True
        self.__show_list(page=listed)
        await interaction.response.edit_message(content=self.render(), view=self)
        return True

    async def __request_scan(
        self,
        *,
        interaction: discord.Interaction[discord.Client],
        target: OverwatchTargetSummary,
    ) -> None:
        try:
            scans_ahead = await self.__overwatch_service.request_scan(
                target_id=target.target_id
            )
        except TargetNotFoundError:
            reply = TARGET_REMOVED_MESSAGE
        except ScanAlreadyQueuedError:
            reply = f"Target {target.number} already has a scan queued or running."
        except Exception as exc:
            handle_error(exc)
            reply = UNEXPECTED_ERROR_MESSAGE
        else:
            behind = f", behind {scans_ahead} scan(s)" if scans_ahead > 0 else ""
            reply = f"Deep scan of target {target.number} queued{behind}."
        await interaction.response.send_message(reply, ephemeral=True)

    async def __ask_to_remove(
        self,
        *,
        interaction: discord.Interaction[discord.Client],
        target: OverwatchTargetSummary,
    ) -> None:
        self.clear_items()
        self.add_item(
            CallbackButton(
                label="Remove",
                on_click=bind_target(action=self.__remove, target=target),
                style=discord.ButtonStyle.danger,
            )
        )
        self.add_item(CallbackButton(label="Back", on_click=self.__back))
        await interaction.response.edit_message(
            content=f"Remove target {target.number}?\n{target_lines(target=target)}",
            view=self,
        )

    async def __back(self, *, interaction: discord.Interaction[discord.Client]) -> None:
        await self.__redraw_list(interaction=interaction, page=self.__page.page)

    async def __remove(
        self,
        *,
        interaction: discord.Interaction[discord.Client],
        target: OverwatchTargetSummary,
    ) -> None:
        try:
            await self.__overwatch_service.remove_target(target_id=target.target_id)
        except TargetNotFoundError:
            await interaction.response.send_message(
                TARGET_REMOVED_MESSAGE, ephemeral=True
            )
            return
        except Exception as exc:
            handle_error(exc)
            await interaction.response.send_message(
                UNEXPECTED_ERROR_MESSAGE, ephemeral=True
            )
            return
        # The service clamps the page, so a page emptied by this removal shows the one before.
        await self.__redraw_list(interaction=interaction, page=self.__page.page)

    async def __send_csv(
        self,
        *,
        interaction: discord.Interaction[discord.Client],
        target: OverwatchTargetSummary,
    ) -> None:
        missing_permissions = missing_posting_permissions(interaction=interaction)
        if missing_permissions:
            await interaction.response.send_message(
                missing_permissions_reply(missing_permissions=missing_permissions),
                ephemeral=True,
            )
            return
        # Redrawing answers the press at once; building the CSV may take longer.
        if not await self.__redraw_list(interaction=interaction, page=self.__page.page):
            return
        try:
            reply = await self.__post_csv(interaction=interaction, target=target)
        except TargetNotFoundError:
            reply = TARGET_REMOVED_MESSAGE
        except Exception as exc:
            handle_error(exc)
            reply = UNEXPECTED_ERROR_MESSAGE
        if reply is not None:
            await interaction.followup.send(reply, ephemeral=True)

    async def __post_csv(
        self,
        *,
        interaction: discord.Interaction[discord.Client],
        target: OverwatchTargetSummary,
    ) -> str | None:
        """Post the target's CSV in the channel; the reply to send instead when there is none."""
        channel_id = interaction.channel_id
        if channel_id is None:
            raise RuntimeError("the CSV button interaction has no channel id")
        target_csv = await self.__overwatch_service.build_csv(
            target_id=target.target_id
        )
        if target_csv.csv_file is None:
            return f"Target {target.number} has no products yet."
        text = (
            f"Overwatch CSV, target {target.number}: {target_parts(target=target)}"
            f" | products {target_csv.product_count}"
        )
        if target_csv.rows_left_out:
            text += (
                f"\n{target_csv.rows_left_out} row(s) could not be built. See the log."
            )
        attachment = discord.File(
            io.BytesIO(target_csv.csv_file.content),
            filename=target_csv.csv_file.filename,
        )
        channel = interaction.client.get_partial_messageable(channel_id)
        await channel.send(text, file=attachment, suppress_embeds=True)
        return None


def bind_target(*, action: TargetAction, target: OverwatchTargetSummary) -> OnClick:
    """A button callback acting on this target's id, whatever number it shows later."""

    async def on_click(*, interaction: discord.Interaction[discord.Client]) -> None:
        await action(interaction=interaction, target=target)

    return on_click
