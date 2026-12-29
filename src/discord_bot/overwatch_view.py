"""The /overwatch list message: one page of targets, each with its own buttons."""

from functools import partial
from typing import Any

import discord

from src.app import (
    ErrorService,
    OverwatchService,
    OverwatchTargetPage,
    OverwatchTargetSummary,
    ScanAlreadyQueuedError,
    TargetCsv,
    TargetNotFoundError,
)
from src.discord_bot.box_view import (
    WARNING_COLOUR,
    BoxItem,
    BoxView,
    page_line,
    paging_buttons,
    text_only_view,
)
from src.discord_bot.callback_button import CallbackButton
from src.discord_bot.error_reply import answer
from src.discord_bot.formatting import csv_attachment, describe_target, timestamp_text
from src.discord_bot.permissions import missing_posting_permissions_reply
from src.discord_bot.target_text import (
    shortened_category_name,
    shortened_category_path,
    shortened_filters,
    target_lines,
    with_search,
)

EMPTY_LIST_MESSAGE = "No overwatch targets. Add one with /overwatch add."
TARGET_REMOVED_MESSAGE = "That target was removed."
LIST_HEADING = "## Watched targets"
CSV_LABEL = "CSV"
SCAN_ICON = "🔄"
REMOVE_ICON = "🗑️"
REMOVE_LABEL = "Stop watching"
KEEP_LABEL = "Keep it"
BUTTONS_EXPLAINED = (
    f"-# **{CSV_LABEL}** posts the saved ads in this channel"
    f" · {SCAN_ICON} looks for new and changed ads now"
    f" · {REMOVE_ICON} stops watching the target"
)


def target_label(*, target: OverwatchTargetSummary) -> str:
    """The name with category and filters, which tell two targets of one name apart."""
    name = with_search(
        target=target, category=f"**{shortened_category_name(target=target)}**"
    )
    details = [shortened_category_path(target=target), shortened_filters(target=target)]
    shown_details = "; ".join(filter(None, details))
    return f"{name} ({shown_details})" if shown_details else name


def target_text(*, target: OverwatchTargetSummary) -> str:
    """What it is, and what is saved of it."""
    last_scan = (
        timestamp_text(target.last_scan_at)
        if target.last_scan_at is not None
        else "not finished yet"
    )
    return "\n".join(
        [
            *target_lines(target=target),
            f"**Saved ads:** {target.product_count} · **Last scan:** {last_scan}",
        ]
    )


def rows_left_out_line(*, count: int) -> str:
    return f"{count} row(s) could not be built. See the log."


def target_csv_text(*, target: OverwatchTargetSummary, target_csv: TargetCsv) -> str:
    """The channel message the CSV is attached to."""
    target_description = describe_target(
        url=target.target_url, search=target.search, filter_lines=target.filter_lines
    )
    text = f"Overwatch CSV: {target_description} | products {target_csv.product_count}"
    if target_csv.products_left_out:
        text += f"\n{rows_left_out_line(count=target_csv.products_left_out)}"
    return text


class TargetView(BoxView):
    """A box whose buttons act on targets, any of which may be removed meanwhile."""

    async def on_error(
        self,
        interaction: discord.Interaction[discord.Client],
        error: Exception,
        item: discord.ui.Item[Any],
        /,
    ) -> None:
        if isinstance(error, TargetNotFoundError):
            await answer(interaction=interaction, text=TARGET_REMOVED_MESSAGE)
        else:
            await super().on_error(interaction, error, item)


class OverwatchListView(TargetView):
    """Ephemeral list of targets; a button acts on the target it stands under."""

    def __init__(
        self,
        *,
        overwatch_service: OverwatchService,
        error_service: ErrorService,
        page: OverwatchTargetPage,
    ) -> None:
        self.__overwatch_service = overwatch_service
        self.__error_service = error_service
        self.__page_number = page.page_number
        items: list[BoxItem] = [discord.ui.TextDisplay(LIST_HEADING)]
        for target in page.targets:
            items += [
                discord.ui.Separator(),
                discord.ui.TextDisplay(target_text(target=target)),
                self.__target_buttons(target=target),
            ]
        items += [
            discord.ui.Separator(),
            discord.ui.TextDisplay(BUTTONS_EXPLAINED),
            *page_line(page_number=page.page_number, page_count=page.page_count),
        ]
        if buttons := paging_buttons(
            page_number=page.page_number,
            page_count=page.page_count,
            show_page=self.__show_page,
        ):
            items.append(discord.ui.ActionRow(*buttons))
        super().__init__(items=items, error_service=error_service)

    def __target_buttons(
        self, *, target: OverwatchTargetSummary
    ) -> discord.ui.ActionRow[Any]:
        return discord.ui.ActionRow(
            CallbackButton(
                label=CSV_LABEL, on_click=partial(self.__send_csv, target=target)
            ),
            CallbackButton(
                emoji=SCAN_ICON, on_click=partial(self.__request_scan, target=target)
            ),
            CallbackButton(
                emoji=REMOVE_ICON,
                on_click=partial(self.__ask_to_remove, target=target),
            ),
        )

    async def __show_page(
        self, *, interaction: discord.Interaction[discord.Client], page_number: int
    ) -> None:
        await self.replace_with(
            interaction=interaction,
            view=await list_view(
                overwatch_service=self.__overwatch_service,
                error_service=self.__error_service,
                page_number=page_number,
            ),
        )

    async def __request_scan(
        self,
        *,
        interaction: discord.Interaction[discord.Client],
        target: OverwatchTargetSummary,
    ) -> None:
        label = target_label(target=target)
        try:
            scans_ahead = await self.__overwatch_service.request_scan(
                target_id=target.target_id
            )
        except ScanAlreadyQueuedError:
            reply = f"{label} already has a scan queued or running."
        else:
            behind = f", behind {scans_ahead} other scan(s)" if scans_ahead > 0 else ""
            reply = f"Scan of {label} queued{behind}."
        await interaction.response.send_message(reply, ephemeral=True)

    async def __ask_to_remove(
        self,
        *,
        interaction: discord.Interaction[discord.Client],
        target: OverwatchTargetSummary,
    ) -> None:
        await self.replace_with(
            interaction=interaction,
            view=RemovalQuestionView(
                overwatch_service=self.__overwatch_service,
                error_service=self.__error_service,
                target=target,
                page_number=self.__page_number,
            ),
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
        await self.__show_page(interaction=interaction, page_number=self.__page_number)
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
                else f"{target_label(target=target)} has no saved ads yet."
            )
            await interaction.followup.send(reply, ephemeral=True)
            return
        channel = interaction.client.get_partial_messageable(channel_id)
        await channel.send(
            target_csv_text(target=target, target_csv=target_csv),
            file=csv_attachment(csv_file=target_csv.csv_file),
            suppress_embeds=True,
        )


class RemovalQuestionView(TargetView):
    """Asks whether to stop watching the target, in place of the list it came from."""

    def __init__(
        self,
        *,
        overwatch_service: OverwatchService,
        error_service: ErrorService,
        target: OverwatchTargetSummary,
        page_number: int,
    ) -> None:
        self.__overwatch_service = overwatch_service
        self.__error_service = error_service
        self.__target_id = target.target_id
        self.__page_number = page_number
        super().__init__(
            items=[
                discord.ui.TextDisplay("## Stop watching this target?"),
                discord.ui.TextDisplay(target_text(target=target)),
                discord.ui.TextDisplay(
                    "It will not be scanned any more. Its saved ads stay in the database."
                ),
                discord.ui.ActionRow(
                    CallbackButton(
                        label=REMOVE_LABEL,
                        on_click=self.__remove,
                        style=discord.ButtonStyle.danger,
                    ),
                    CallbackButton(label=KEEP_LABEL, on_click=self.__show_list),
                ),
            ],
            error_service=error_service,
            colour=WARNING_COLOUR,
        )

    async def __remove(
        self, *, interaction: discord.Interaction[discord.Client]
    ) -> None:
        await self.__overwatch_service.remove_target(target_id=self.__target_id)
        # The service clamps the page, so a page emptied by this removal shows the one before.
        await self.__show_list(interaction=interaction)

    async def __show_list(
        self, *, interaction: discord.Interaction[discord.Client]
    ) -> None:
        await self.replace_with(
            interaction=interaction,
            view=await list_view(
                overwatch_service=self.__overwatch_service,
                error_service=self.__error_service,
                page_number=self.__page_number,
            ),
        )


async def list_view(
    *,
    overwatch_service: OverwatchService,
    error_service: ErrorService,
    page_number: int,
) -> discord.ui.LayoutView:
    """The list as it is now, one line when no target is left."""
    page = await overwatch_service.list_targets(page_number=page_number)
    if not page.targets:
        return text_only_view(EMPTY_LIST_MESSAGE)
    return OverwatchListView(
        overwatch_service=overwatch_service, error_service=error_service, page=page
    )
