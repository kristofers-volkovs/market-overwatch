"""Shared Discord fixtures: a mocked Interaction from the owner, in one channel."""

from unittest.mock import MagicMock

import discord
import pytest
from pytest_mock import MockerFixture

OWNER_ID = 1001
OTHER_USER_ID = 2002
CHANNEL_ID = 3003


@pytest.fixture
def interaction(mocker: MockerFixture) -> MagicMock:
    """Mocked discord.Interaction from OWNER_ID in CHANNEL_ID; awaitable send_message, 42 ms latency."""
    mock: MagicMock = mocker.MagicMock(spec=discord.Interaction)
    mock.response = mocker.AsyncMock(spec=discord.InteractionResponse)
    mock.client.latency = 0.042
    mock.user.id = OWNER_ID
    mock.channel_id = CHANNEL_ID
    return mock
