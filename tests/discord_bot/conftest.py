"""Shared Discord fixtures: a mocked Interaction in one channel."""

from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from pytest_mock import MockerFixture

from src.app import OverwatchService

CHANNEL_ID = 3003
# Everything /scrape needs to post its result, in a channel or a thread.
POSTING_PERMISSIONS = discord.Permissions(
    send_messages=True, send_messages_in_threads=True, attach_files=True
)


@pytest.fixture
def interaction(mocker: MockerFixture) -> MagicMock:
    """Mocked discord.Interaction in text channel CHANNEL_ID, where the bot may post;
    awaitable response methods and edit_original_response, 42 ms latency."""
    mock: MagicMock = mocker.MagicMock(spec=discord.Interaction)
    mock.response = mocker.AsyncMock(spec=discord.InteractionResponse)
    mock.edit_original_response = mocker.AsyncMock()
    mock.client.latency = 0.042
    mock.channel_id = CHANNEL_ID
    mock.channel = mocker.MagicMock(spec=discord.TextChannel)
    mock.app_permissions = POSTING_PERMISSIONS
    return mock


@pytest.fixture
def overwatch_service_mock(mocker: MockerFixture) -> AsyncMock:
    """OverwatchService stand-in; each test sets the answers it needs."""
    mock: AsyncMock = mocker.AsyncMock(spec=OverwatchService)
    return mock
