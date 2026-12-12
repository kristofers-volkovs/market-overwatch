"""Shared Discord fixtures: mocked Interactions in one channel."""

from collections.abc import Callable
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from pytest_mock import MockerFixture

from src.app import OverwatchService

type NewInteraction = Callable[[], MagicMock]

CHANNEL_ID = 3003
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
