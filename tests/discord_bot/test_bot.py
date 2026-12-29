from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from discord import app_commands

from src.discord_bot import ChannelNotifier, OverwatchBot, build_bot
from tests.discord_bot.conftest import ephemeral_reply


@pytest.fixture
async def bot(error_service_mock: AsyncMock) -> OverwatchBot:
    return build_bot(
        status_service=MagicMock(),
        scrape_service=MagicMock(),
        overwatch_service=MagicMock(),
        scan_report_service=MagicMock(),
        settings_service=MagicMock(),
        error_service=error_service_mock,
        scrape_notifier=ChannelNotifier(),
        guild_id=None,
    )


async def test_messages_notify_nobody(bot: OverwatchBot) -> None:
    """Messages repeat words from ads and searches, `@everyone` included."""
    assert bot.allowed_mentions is not None
    assert bot.allowed_mentions.to_dict() == discord.AllowedMentions.none().to_dict()


@pytest.mark.parametrize("already_answered", [False, True])
async def test_what_a_command_raises_is_saved_and_answered_without_internals(
    bot: OverwatchBot,
    interaction: MagicMock,
    error_service_mock: AsyncMock,
    already_answered: bool,
) -> None:
    interaction.response.is_done.return_value = already_answered
    cause = RuntimeError("secret")
    command = MagicMock()
    command.name = "overwatch list"

    await bot.tree.on_error(
        interaction, app_commands.CommandInvokeError(command, cause)
    )

    error_service_mock.save.assert_awaited_once_with(error=cause)
    assert ephemeral_reply(interaction=interaction) == (
        "Something went wrong. See the log."
    )
