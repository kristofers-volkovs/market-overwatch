"""Shared Discord fixtures: mocked Interactions in one channel."""

from collections.abc import Callable
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from discord.ui.view import BaseView
from pytest_mock import MockerFixture

from src.app import ErrorService, FilterForm, OverwatchService
from src.discord_bot.filter_view import FilterPrompt
from src.products import FilterChoice, FilterField, FilterKind, FilterValue

if TYPE_CHECKING:
    # Importing it at run time hits a circular import inside discord.py.
    from discord.types.interactions import SelectMessageComponentInteractionData

type NewInteraction = Callable[[], MagicMock]

CHANNEL_ID = 3003
URL = "https://www.ss.lv/lv/electronics/computers/completing-pc/video/sell/"
PRICE = FilterField(key="price", label="Cena", kind=FilterKind.RANGE_TEXT)
CONDITION = FilterField(
    key="condition",
    label="Stāv.",
    kind=FilterKind.CHOICE,
    choices=(
        FilterChoice(value="new", label="jauna"),
        FilterChoice(value="used", label="lietota"),
    ),
)
PRICE_MAXIMUM_300 = FilterValue(
    key="price", label="Cena", maximum="300", display="max 300"
)
CONDITION_USED = FilterValue(
    key="condition", label="Stāv.", value="used", display="lietota"
)
# Everything the bot needs to post a CSV, in a channel or a thread.
POSTING_PERMISSIONS = discord.Permissions(
    send_messages=True, send_messages_in_threads=True, attach_files=True
)


@pytest.fixture
def new_interaction(mocker: MockerFixture) -> NewInteraction:
    """Builds mocked discord.Interactions in text channel CHANNEL_ID, where the bot may post;
    awaitable response, followup, edit_original_response and channel send, 42 ms latency."""

    def build() -> MagicMock:
        mock: MagicMock = mocker.MagicMock(spec=discord.Interaction)
        mock.response = mocker.AsyncMock(spec=discord.InteractionResponse)
        mock.followup = mocker.AsyncMock(spec=discord.Webhook)
        mock.edit_original_response = mocker.AsyncMock()
        mock.client.latency = 0.042
        mock.client.get_partial_messageable.return_value = mocker.AsyncMock(
            spec=discord.PartialMessageable
        )
        mock.channel_id = CHANNEL_ID
        mock.channel = mocker.MagicMock(spec=discord.TextChannel)
        mock.app_permissions = POSTING_PERMISSIONS
        return mock

    return build


@pytest.fixture
def interaction(new_interaction: NewInteraction) -> MagicMock:
    return new_interaction()


@pytest.fixture
def overwatch_service_mock(mocker: MockerFixture) -> AsyncMock:
    """OverwatchService stand-in; each test sets the answers it needs."""
    mock: AsyncMock = mocker.AsyncMock(spec=OverwatchService)
    return mock


@pytest.fixture
def error_service_mock(mocker: MockerFixture) -> AsyncMock:
    mock: AsyncMock = mocker.AsyncMock(spec=ErrorService)
    return mock


@pytest.fixture
def component_interaction(new_interaction: NewInteraction) -> MagicMock:
    """A second interaction: a press on the filter prompt."""
    return new_interaction()


def original_reply(*, interaction: MagicMock) -> str:
    """The text the deferred reply was edited to, after checking it carries no view."""
    interaction.edit_original_response.assert_awaited_once()
    keyword_arguments = interaction.edit_original_response.await_args.kwargs
    assert "view" not in keyword_arguments
    content: str = keyword_arguments["content"]
    return content


def shown_prompt(*, interaction: MagicMock) -> FilterPrompt:
    interaction.edit_original_response.assert_awaited_once()
    keyword_arguments = interaction.edit_original_response.await_args.kwargs
    prompt = keyword_arguments["view"]
    assert isinstance(prompt, FilterPrompt)
    assert keyword_arguments["content"] == prompt.render()
    return prompt


def confirm_reply(*, interaction: MagicMock) -> str:
    """The text the prompt was edited to on confirming, after checking the view is gone."""
    interaction.response.edit_message.assert_awaited_once()
    keyword_arguments = interaction.response.edit_message.await_args.kwargs
    assert keyword_arguments["view"] is None
    content: str = keyword_arguments["content"]
    return content


def replaced_by(*, interaction: MagicMock) -> discord.ui.LayoutView:
    """The view the press put in place of the one that was pressed."""
    interaction.response.edit_message.assert_awaited_once()
    view = interaction.response.edit_message.await_args.kwargs["view"]
    assert isinstance(view, discord.ui.LayoutView)
    return view


def texts(view: discord.ui.LayoutView) -> list[str]:
    return [
        item.content
        for item in view.walk_children()
        if isinstance(item, discord.ui.TextDisplay)
    ]


def ephemeral_reply(*, interaction: MagicMock) -> str:
    """The one ephemeral text, sent as the answer or as a follow-up after it."""
    calls = [
        *interaction.response.send_message.await_args_list,
        *interaction.followup.send.await_args_list,
    ]
    assert len(calls) == 1
    positional_arguments, keyword_arguments = calls[0]
    assert keyword_arguments["ephemeral"] is True
    content: str = positional_arguments[0]
    return content


def buttons(*, view: BaseView) -> list[discord.ui.Button[Any]]:
    return [
        child for child in view.walk_children() if isinstance(child, discord.ui.Button)
    ]


def button_label(button: discord.ui.Button[Any]) -> str:
    """The label, or the emoji of a button that is only an icon."""
    return button.label or str(button.emoji)


def button_labels(*, view: BaseView) -> list[str]:
    return [button_label(button) for button in buttons(view=view)]


def button_labeled(*, view: BaseView, label: str) -> discord.ui.Button[Any]:
    [button] = [
        button for button in buttons(view=view) if button_label(button) == label
    ]
    return button


async def dispatch_press(
    *, view: discord.ui.View, label: str, interaction: MagicMock
) -> None:
    """Press a button the way discord.py does: a finished view does not answer."""
    task = view._dispatch_item(button_labeled(view=view, label=label), interaction)
    assert task is not None, "the view is finished"
    await task


def with_fields(*, service_mock: AsyncMock) -> None:
    """The category offers a price and a condition filter."""
    service_mock.read_filter_form.return_value = FilterForm(
        target_url=URL, fields=(PRICE, CONDITION)
    )


def pick(*, select: discord.ui.Select[Any], values: list[str]) -> None:
    """Hold `values` as picked, the way discord.py does when a select interaction arrives."""
    data: SelectMessageComponentInteractionData = {
        "component_type": 3,
        "custom_id": select.custom_id,
        "values": values,
    }
    select._refresh_state(MagicMock(spec=discord.Interaction), data)
