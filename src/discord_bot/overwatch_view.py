"""The /overwatch list message: one page of targets with CSV, Scan and Remove buttons."""

from functools import partial
from typing import Any

import discord

from src.app import (
    OverwatchService,
    OverwatchTargetPage,
    OverwatchTargetSummary,
    ScanAlreadyQueuedError,
    TargetCsv,
    TargetNotFoundError,
)
from src.configs import handle_error
from src.discord_bot.callback_button import CallbackButton
from src.discord_bot.formatting import (
    UNEXPECTED_ERROR_MESSAGE,
    csv_attachment,
    describe_target,
    link_without_preview,
    shorten,
)
from src.discord_bot.permissions import missing_posting_permissions_reply

LIST_VIEW_TIMEOUT_SECONDS = 900.0
# Five targets of two lines each stay under Discord's 2000 characters with these caps.
MAX_LIST_URL_LENGTH = 120
MAX_LIST_SEARCH_LENGTH = 50
MAX_LIST_FILTERS_LENGTH = 80
EMPTY_LIST_MESSAGE = "No overwatch targets. Add one with /overwatch add."
TARGET_REMOVED_MESSAGE = "That target was removed."
PAGING_ROW = 3


def target_lines(*, target: OverwatchTargetSummary) -> str:
    """The target's two lines: what it watches, then its filters, last scan and products."""
    first_line = (
        f"{target.number}. {target.product_type} · {target.product_category}"
        f" · {link_without_preview(url=target.target_url, limit=MAX_LIST_URL_LENGTH)}"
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


def rows_left_out_line(*, count: int) -> str:
    return f"{count} row(s) could not be built. See the log."


def target_csv_text(*, target: OverwatchTargetSummary, target_csv: TargetCsv) -> str:
    """The channel message the CSV is attached to."""
    target_description = describe_target(
        url=target.target_url, search=target.search, filter_lines=target.filter_lines
    )
    text = (
        f"Overwatch CSV, target {target.number}: {target_description}"
        f" | products {target_csv.product_count}"
    )
    if target_csv.products_left_out:
        text += f"\n{rows_left_out_line(count=target_csv.products_left_out)}"
    return text


class OverwatchListView(discord.ui.View):
    """Ephemeral list of targets; buttons act on the target ids the shown page holds."""

    def __init__(
        self, *, overwatch_service: OverwatchService, page: OverwatchTargetPage
    ) -> None:
        super().__init__(timeout=LIST_VIEW_TIMEOUT_SECONDS)
        self.__overwatch_service = overwatch_service
        self.__set_page(page=page)

    def render(self) -> str:
        heading = (
            f"Overwatch targets, page {self.__page.page_number}"
            f"/{self.__page.page_count}"
        )
        return "\n".join(
            [heading, *(target_lines(target=target) for target in self.__page.targets)]
        )

    async def on_error(
        self,
        interaction: discord.Interaction[discord.Client],
        error: Exception,
        _item: discord.ui.Item[Any],
        /,
    ) -> None:
        """Answer a failed button press once, without internals."""
        if isinstance(error, TargetNotFoundError):
            reply = TARGET_REMOVED_MESSAGE
        else:
            handle_error(error)
            reply = UNEXPECTED_ERROR_MESSAGE
        if interaction.response.is_done():
            await interaction.followup.send(reply, ephemeral=True)
        else:
            await interaction.response.send_message(reply, ephemeral=True)

    def __set_page(self, *, page: OverwatchTargetPage) -> None:
        self.__page = page
        self.clear_items()
        for row, (action, label) in enumerate(
            (
                (self.__send_csv, "CSV"),
                (self.__request_scan, "Scan"),
                (self.__ask_to_remove, "Remove"),
            )
        ):
            for target in page.targets:
                self.add_item(
                    CallbackButton(
                        label=f"{label} {target.number}",
                        on_click=partial(action, target=target),
                        row=row,
                    )
                )
        previous_button = CallbackButton(
            label="◀ Prev",
            on_click=partial(self.__redraw_list, page_number=page.page_number - 1),
            row=PAGING_ROW,
        )
        previous_button.disabled = page.page_number <= 1
        next_button = CallbackButton(
            label="Next ▶",
            on_click=partial(self.__redraw_list, page_number=page.page_number + 1),
            row=PAGING_ROW,
        )
        next_button.disabled = page.page_number >= page.page_count
        self.add_item(previous_button)
        self.add_item(next_button)

    async def __redraw_list(
        self, *, interaction: discord.Interaction[discord.Client], page_number: int
    ) -> None:
        fresh_page = await self.__overwatch_service.list_targets(
            page_number=page_number
        )
        if not fresh_page.targets:
            self.stop()
            await interaction.response.edit_message(
                content=EMPTY_LIST_MESSAGE, view=None
            )
            return
        self.__set_page(page=fresh_page)
        await interaction.response.edit_message(content=self.render(), view=self)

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
        except ScanAlreadyQueuedError:
            reply = f"Target {target.number} already has a scan queued or running."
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
                on_click=partial(self.__remove, target=target),
                style=discord.ButtonStyle.danger,
            )
        )
        self.add_item(
            CallbackButton(
                label="Back",
                on_click=partial(
                    self.__redraw_list, page_number=self.__page.page_number
                ),
            )
        )
        await interaction.response.edit_message(
            content=f"Remove target {target.number}?\n{target_lines(target=target)}",
            view=self,
        )

    async def __remove(
        self,
        *,
        interaction: discord.Interaction[discord.Client],
        target: OverwatchTargetSummary,
    ) -> None:
        await self.__overwatch_service.remove_target(target_id=target.target_id)
        # The service clamps the page, so a page emptied by this removal shows the one before.
        await self.__redraw_list(
            interaction=interaction, page_number=self.__page.page_number
        )

    async def __send_csv(
        self,
        *,
        interaction: discord.Interaction[discord.Client],
        target: OverwatchTargetSummary,
    ) -> None:
        refusal = missing_posting_permissions_reply(interaction=interaction)
        if refusal is not None:
            await interaction.response.send_message(refusal, ephemeral=True)
            return
        # Redrawing answers the press at once; building the CSV may take longer.
        await self.__redraw_list(
            interaction=interaction, page_number=self.__page.page_number
        )
        channel_id = interaction.channel_id
        if channel_id is None:
            raise RuntimeError("the CSV button interaction has no channel id")
        target_csv = await self.__overwatch_service.build_csv(
            target_id=target.target_id
        )
        if target_csv.csv_file is None:
            reply = (
                rows_left_out_line(count=target_csv.products_left_out)
                if target_csv.products_left_out
                else f"Target {target.number} has no products yet."
            )
            await interaction.followup.send(reply, ephemeral=True)
            return
        channel = interaction.client.get_partial_messageable(channel_id)
        await channel.send(
            target_csv_text(target=target, target_csv=target_csv),
            file=csv_attachment(csv_file=target_csv.csv_file),
            suppress_embeds=True,
        )
