from collections.abc import Awaitable, Callable
from typing import cast
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from pytest_mock import MockerFixture

from src.app import StatusReport, StatusService
from src.discord_bot.cogs import StatusCog

type PingCallback = Callable[
    [StatusCog, discord.Interaction[discord.Client]], Awaitable[None]
]


@pytest.fixture
def status_service_mock(mocker: MockerFixture) -> AsyncMock:
    """StatusService stand-in; set get_status.return_value per test."""
    mock: AsyncMock = mocker.AsyncMock(spec=StatusService)
    return mock


@pytest.fixture
def interaction(mocker: MockerFixture) -> MagicMock:
    """Mocked discord.Interaction: awaitable response.send_message, 42 ms latency."""
    mock: MagicMock = mocker.MagicMock(spec=discord.Interaction)
    mock.response = mocker.AsyncMock(spec=discord.InteractionResponse)
    mock.client.latency = 0.042
    return mock


async def invoke_ping(*, cog: StatusCog, interaction: MagicMock) -> None:
    """Await the /ping callback the way discord.py would, minus the gateway."""
    callback = cast(PingCallback, cog.ping.callback)
    await callback(cog, interaction)


class TestPing:
    async def test_replies_ephemerally_with_formatted_report(
        self, status_service_mock: AsyncMock, interaction: MagicMock
    ) -> None:
        status_service_mock.get_status.return_value = StatusReport(
            database_ok=True, migration_revision="0001"
        )

        await invoke_ping(
            cog=StatusCog(status_service=status_service_mock), interaction=interaction
        )

        interaction.response.send_message.assert_awaited_once()
        args, kwargs = interaction.response.send_message.await_args
        assert kwargs["ephemeral"] is True
        assert "Database: reachable" in args[0]
        assert "Migration revision: 0001" in args[0]
        assert "Gateway latency: 42 ms" in args[0]

    async def test_reports_unreachable_database_and_unknown_revision(
        self, status_service_mock: AsyncMock, interaction: MagicMock
    ) -> None:
        status_service_mock.get_status.return_value = StatusReport(
            database_ok=False, migration_revision=None
        )

        await invoke_ping(
            cog=StatusCog(status_service=status_service_mock), interaction=interaction
        )

        content = interaction.response.send_message.await_args.args[0]
        assert "Database: UNREACHABLE" in content
        assert "Migration revision: unknown" in content
