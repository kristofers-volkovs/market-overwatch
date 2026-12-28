"""The /overwatch list message: one page of targets, each with its own buttons."""

from collections.abc import Sequence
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
    shorten,
)
from src.discord_bot.permissions import missing_posting_permissions_reply

LIST_VIEW_TIMEOUT_SECONDS = 900.0
# Five targets stay under the 4000 characters of a message's texts with these caps, as
# no target has both search words and filters.
MAX_LINKED_URL_LENGTH = 250
MAX_LIST_SEARCH_LENGTH = 100
MAX_LIST_CATEGORY_LENGTH = 80
MAX_LIST_FILTERS_LENGTH = 200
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
LIST_COLOUR = discord.Colour.blurple()
WARNING_COLOUR = discord.Colour.red()


def shortened_category_path(*, target: OverwatchTargetSummary) -> str:
    """Where on ss.lv it is: `electronics / computers / pc`."""
    path = target.category_path.replace("/", " / ")
    return shorten(text=path, limit=MAX_LIST_CATEGORY_LENGTH)


def shortened_filters(*, target: OverwatchTargetSummary) -> str:
    return shorten(text=", ".join(target.filter_lines), limit=MAX_LIST_FILTERS_LENGTH)


def shortened_category_name(*, target: OverwatchTargetSummary) -> str:
    return shorten(
        text=target.category_name or "all of ss.lv", limit=MAX_LIST_CATEGORY_LENGTH
    )


def with_search(*, target: OverwatchTargetSummary, category: str) -> str:
    """The category, as it is to be shown, after the search words when there are any."""
    if not target.search:
        return category
    search = shorten(text=target.search, limit=MAX_LIST_SEARCH_LENGTH)
    # As code nothing in the words is drawn as a link or other markup.
    return f"`{search.replace('`', "'")}` in {category}"


def target_label(*, target: OverwatchTargetSummary) -> str:
    """The name with category and filters, which tell two targets of one name apart."""
    name = with_search(
        target=target, category=f"**{shortened_category_name(target=target)}**"
    )
    details = [shortened_category_path(target=target), shortened_filters(target=target)]
    shown_details = "; ".join(filter(None, details))
    return f"{name} ({shown_details})" if shown_details else name


def target_text(*, target: OverwatchTargetSummary) -> str:
    """The linked name, where on ss.lv it is, its filters, and what is saved of it."""
    category = shortened_category_name(target=target)
    if len(target.target_url) <= MAX_LINKED_URL_LENGTH:
        category = f"[{category}]({target.target_url})"
    lines = [f"### {with_search(target=target, category=category)}"]
    if target.category_path:
        lines.append(f"-# {shortened_category_path(target=target)}")
    if target.filter_lines:
        lines.append(f"**Filters:** {shortened_filters(target=target)}")
    # Discord shows <t:UNIX:f> in the reader's own time zone.
    last_scan = (
        f"<t:{int(target.last_scan_at.timestamp())}:f>"
        if target.last_scan_at is not None
        else "not finished yet"
    )
    lines.append(f"**Saved ads:** {target.product_count} · **Last scan:** {last_scan}")
    return "\n".join(lines)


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


class OverwatchListView(discord.ui.LayoutView):
    """Ephemeral list of targets; a button acts on the target it stands under."""

    def __init__(
        self, *, overwatch_service: OverwatchService, page: OverwatchTargetPage
    ) -> None:
        super().__init__(timeout=LIST_VIEW_TIMEOUT_SECONDS)
        self.__overwatch_service = overwatch_service
        self.__show_page(page=page)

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

    def __show_page(self, *, page: OverwatchTargetPage) -> None:
        self.__page_number = page.page_number
        items: list[discord.ui.Item[Any]] = [discord.ui.TextDisplay(LIST_HEADING)]
        for target in page.targets:
            items += [
                discord.ui.Separator(),
                discord.ui.TextDisplay(target_text(target=target)),
                self.__target_buttons(target=target),
            ]
        items += [discord.ui.Separator(), discord.ui.TextDisplay(BUTTONS_EXPLAINED)]
        if page.page_count > 1:
            items += [
                discord.ui.TextDisplay(f"Page {page.page_number} of {page.page_count}"),
                self.__paging_buttons(page=page),
            ]
        self.__show(items=items, colour=LIST_COLOUR)

    def __show(
        self, *, items: Sequence[discord.ui.Item[Any]], colour: discord.Colour
    ) -> None:
        self.clear_items()
        self.add_item(discord.ui.Container(*items, accent_colour=colour))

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

    def __paging_buttons(
        self, *, page: OverwatchTargetPage
    ) -> discord.ui.ActionRow[Any]:
        return discord.ui.ActionRow(
            CallbackButton(
                label="◀ Previous",
                on_click=partial(self.__redraw_list, page_number=page.page_number - 1),
                disabled=page.page_number <= 1,
            ),
            CallbackButton(
                label="Next ▶",
                on_click=partial(self.__redraw_list, page_number=page.page_number + 1),
                disabled=page.page_number >= page.page_count,
            ),
        )

    async def __redraw_list(
        self, *, interaction: discord.Interaction[discord.Client], page_number: int
    ) -> None:
        fresh_page = await self.__overwatch_service.list_targets(
            page_number=page_number
        )
        if not fresh_page.targets:
            self.stop()
            # A message sent as a layout takes no plain text any more.
            empty_list = discord.ui.LayoutView()
            empty_list.add_item(discord.ui.TextDisplay(EMPTY_LIST_MESSAGE))
            await interaction.response.edit_message(view=empty_list)
            return
        self.__show_page(page=fresh_page)
        await interaction.response.edit_message(view=self)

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
        self.__show(
            items=[
                discord.ui.TextDisplay("## Stop watching this target?"),
                discord.ui.TextDisplay(target_text(target=target)),
                discord.ui.TextDisplay(
                    "It will not be scanned any more. Its saved ads stay in the database."
                ),
                discord.ui.ActionRow(
                    CallbackButton(
                        label=REMOVE_LABEL,
                        on_click=partial(self.__remove, target=target),
                        style=discord.ButtonStyle.danger,
                    ),
                    CallbackButton(
                        label=KEEP_LABEL,
                        on_click=partial(
                            self.__redraw_list, page_number=self.__page_number
                        ),
                    ),
                ),
            ],
            colour=WARNING_COLOUR,
        )
        await interaction.response.edit_message(view=self)

    async def __remove(
        self,
        *,
        interaction: discord.Interaction[discord.Client],
        target: OverwatchTargetSummary,
    ) -> None:
        await self.__overwatch_service.remove_target(target_id=target.target_id)
        # The service clamps the page, so a page emptied by this removal shows the one before.
        await self.__redraw_list(
            interaction=interaction, page_number=self.__page_number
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
            interaction=interaction, page_number=self.__page_number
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
