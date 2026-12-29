from collections.abc import Awaitable, Callable
from typing import Any, cast
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from pytest_mock import MockerFixture

from src.app import SettingInputError, SettingKey, SettingsService, SettingSummary
from src.discord_bot.cogs.settings import SettingsCog
from src.discord_bot.settings_view import SettingModal, SettingsView
from tests.discord_bot.conftest import ephemeral_reply, pick, replaced_by, texts

type SettingsCallback = Callable[
    [SettingsCog, discord.Interaction[discord.Client]], Awaitable[None]
]


def setting(*, key: SettingKey, name: str, value: str, default: str) -> SettingSummary:
    return SettingSummary(
        key=key, name=name, value=value, default=default, input_hint="90m, 2h or 1d"
    )


SHALLOW_SUMMARY = setting(
    key=SettingKey.SHALLOW_SCAN_INTERVAL,
    name="Shallow scan interval",
    value="90m",
    default="1h",
)
DEEP_SUMMARY = setting(
    key=SettingKey.DEEP_SCAN_INTERVAL,
    name="Deep scan interval",
    value="24h",
    default="24h",
)


@pytest.fixture
def settings_service_mock(mocker: MockerFixture) -> AsyncMock:
    mock: AsyncMock = mocker.AsyncMock(spec=SettingsService)
    summaries = (SHALLOW_SUMMARY, DEEP_SUMMARY)
    mock.list_settings.return_value = summaries
    mock.get_setting.side_effect = {
        summary.key: summary for summary in summaries
    }.__getitem__
    return mock


@pytest.fixture
async def view(
    settings_service_mock: AsyncMock, error_service_mock: AsyncMock
) -> SettingsView:
    return SettingsView(
        settings_service=settings_service_mock, error_service=error_service_mock
    )


def edit_select(view: discord.ui.LayoutView) -> discord.ui.Select[Any]:
    [select] = [
        item for item in view.walk_children() if isinstance(item, discord.ui.Select)
    ]
    return select


async def open_modal(
    *,
    view: SettingsView,
    name: str,
    interaction: MagicMock,
) -> SettingModal:
    select = edit_select(view)
    [value] = [option.value for option in select.options if option.label == name]
    pick(select=select, values=[value])
    await select.callback(interaction)
    interaction.response.send_modal.assert_awaited_once()
    modal = interaction.response.send_modal.await_args.args[0]
    assert isinstance(modal, SettingModal)
    return modal


def text_input(modal: SettingModal) -> discord.ui.TextInput[Any]:
    [value_input] = modal.children
    assert isinstance(value_input, discord.ui.TextInput)
    return value_input


async def test_the_command_shows_every_setting_and_offers_to_edit_it(
    settings_service_mock: AsyncMock,
    error_service_mock: AsyncMock,
    interaction: MagicMock,
) -> None:
    cog = SettingsCog(
        settings_service=settings_service_mock, error_service=error_service_mock
    )

    await cast(SettingsCallback, cog.show_settings.callback)(cog, interaction)

    keyword_arguments = interaction.response.send_message.await_args.kwargs
    assert keyword_arguments["ephemeral"] is True
    view = keyword_arguments["view"]
    assert texts(view) == [
        "## Settings\n**Shallow scan interval:** 90m\n**Deep scan interval:** 24h"
    ]
    assert [
        (option.label, option.description) for option in edit_select(view).options
    ] == [
        ("Shallow scan interval", "Default: 1h"),
        ("Deep scan interval", "Default: 24h"),
    ]


async def test_a_pick_opens_a_window_with_the_value_of_now(
    view: SettingsView,
    settings_service_mock: AsyncMock,
    interaction: MagicMock,
) -> None:
    changed_since = SHALLOW_SUMMARY.model_copy(update={"value": "2h"})
    settings_service_mock.get_setting.side_effect = {
        changed_since.key: changed_since
    }.__getitem__

    modal = await open_modal(
        view=view, name=SHALLOW_SUMMARY.name, interaction=interaction
    )

    assert modal.title == "Shallow scan interval"
    assert text_input(modal).default == "2h"
    assert text_input(modal).placeholder == "90m, 2h or 1d"


@pytest.mark.parametrize("is_refused", [False, True])
async def test_the_message_is_drawn_anew_and_a_refusal_told_beside_it(
    view: SettingsView,
    settings_service_mock: AsyncMock,
    interaction: MagicMock,
    component_interaction: MagicMock,
    mocker: MockerFixture,
    is_refused: bool,
) -> None:
    modal = await open_modal(view=view, name=DEEP_SUMMARY.name, interaction=interaction)
    if is_refused:
        settings_service_mock.edit.side_effect = SettingInputError("at least 1m")
    mocker.patch.object(
        discord.ui.TextInput,
        "value",
        new_callable=mocker.PropertyMock,
        return_value="0",
    )

    await modal.on_submit(component_interaction)

    settings_service_mock.edit.assert_awaited_once_with(key=DEEP_SUMMARY.key, text="0")
    drawn = replaced_by(interaction=component_interaction)
    assert isinstance(drawn, SettingsView)
    # Discord sends nothing when the option a select still shows is picked again.
    assert edit_select(drawn).custom_id != edit_select(view).custom_id
    if is_refused:
        assert ephemeral_reply(interaction=component_interaction) == (
            "Deep scan interval: at least 1m."
        )
    else:
        component_interaction.followup.send.assert_not_awaited()


async def test_an_unexpected_error_of_the_window_is_saved_and_answered(
    view: SettingsView,
    error_service_mock: AsyncMock,
    interaction: MagicMock,
    component_interaction: MagicMock,
) -> None:
    modal = await open_modal(view=view, name=DEEP_SUMMARY.name, interaction=interaction)
    error = OSError("database away")

    await modal.on_error(component_interaction, error)

    error_service_mock.save.assert_awaited_once_with(error=error)
    assert ephemeral_reply(interaction=component_interaction) == (
        "Something went wrong. See the log."
    )
