"""A message drawn as one box: what the lists, their questions and details share."""

from collections.abc import Awaitable, Sequence
from functools import partial
from typing import Any, Protocol

import discord
from discord.utils import MISSING

from src.app import ErrorService
from src.discord_bot.callback_button import CallbackButton
from src.discord_bot.error_reply import answer_unexpected_error

VIEW_TIMEOUT_SECONDS = 900.0
LIST_COLOUR = discord.Colour.blurple()
WARNING_COLOUR = discord.Colour.red()

type BoxItem = discord.ui.Item[Any]


class ShowPage(Protocol):
    def __call__(
        self, *, interaction: discord.Interaction[discord.Client], page_number: int
    ) -> Awaitable[None]: ...


class BoxView(discord.ui.LayoutView):
    """Never changes once shown: a redraw puts another view in its place."""

    def __init__(
        self,
        *,
        items: Sequence[BoxItem],
        error_service: ErrorService,
        colour: discord.Colour = LIST_COLOUR,
    ) -> None:
        super().__init__(timeout=VIEW_TIMEOUT_SECONDS)
        self._error_service = error_service
        self.add_item(discord.ui.Container(*items, accent_colour=colour))

    async def on_error(
        self,
        interaction: discord.Interaction[discord.Client],
        error: Exception,
        _item: discord.ui.Item[Any],
        /,
    ) -> None:
        await self.answer_error(interaction=interaction, error=error)

    async def answer_error(
        self, *, interaction: discord.Interaction[discord.Client], error: Exception
    ) -> None:
        """Also for a window opened from the message."""
        await answer_unexpected_error(
            interaction=interaction, error=error, error_service=self._error_service
        )

    async def replace_with(
        self,
        *,
        interaction: discord.Interaction[discord.Client],
        view: discord.ui.LayoutView,
        attachments: Sequence[discord.File] = MISSING,
    ) -> None:
        """Redraw the message as `view`; without `attachments` its files stay."""
        await interaction.response.edit_message(view=view, attachments=attachments)
        # Not before: when Discord refuses the edit, this view's buttons are still there.
        self.stop()


def text_only_view(text: str) -> discord.ui.LayoutView:
    """A message sent as a layout takes no plain text any more."""
    view = discord.ui.LayoutView()
    view.add_item(discord.ui.TextDisplay(text))
    return view


def page_line(*, page_number: int, page_count: int) -> list[BoxItem]:
    """`Page P of Q`, when there is more than one."""
    if page_count <= 1:
        return []
    return [discord.ui.TextDisplay(f"Page {page_number} of {page_count}")]


def paging_buttons(
    *, page_number: int, page_count: int, show_page: ShowPage
) -> list[CallbackButton]:
    if page_count <= 1:
        return []
    return [
        CallbackButton(
            label="◀ Previous",
            on_click=partial(show_page, page_number=page_number - 1),
            disabled=page_number <= 1,
        ),
        CallbackButton(
            label="Next ▶",
            on_click=partial(show_page, page_number=page_number + 1),
            disabled=page_number >= page_count,
        ),
    ]
