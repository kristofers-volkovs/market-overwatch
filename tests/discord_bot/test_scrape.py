from collections.abc import Awaitable, Callable
from typing import cast
from unittest.mock import AsyncMock, MagicMock

import discord
import pytest
from pytest_mock import MockerFixture

from src.app import (
    InvalidScrapeUrlError,
    ScrapeAlreadyRunningError,
    ScrapeService,
    ScrapeStarted,
    StatusReport,
    StatusService,
)
from src.discord_bot.cogs import ScrapeCog, StatusCog
from src.discord_bot.owner import NOT_OWNER_MESSAGE
from tests.discord_bot.conftest import CHANNEL_ID, OTHER_USER_ID, OWNER_ID

type ScrapeCallback = Callable[
    [ScrapeCog, discord.Interaction[discord.Client], str, int], Awaitable[None]
]
type PingCallback = Callable[
    [StatusCog, discord.Interaction[discord.Client]], Awaitable[None]
]

URL = "https://www.ss.lv/lv/electronics/computers/completing-pc/video/sell/"


@pytest.fixture
def scrape_service_mock(mocker: MockerFixture) -> AsyncMock:
    """ScrapeService stand-in; set start_scrape.return_value or side_effect per test."""
    mock: AsyncMock = mocker.AsyncMock(spec=ScrapeService)
    return mock


@pytest.fixture
def cog(scrape_service_mock: AsyncMock) -> ScrapeCog:
    return ScrapeCog(scrape_service=scrape_service_mock, owner_id=OWNER_ID)


async def invoke_scrape(
    *, cog: ScrapeCog, interaction: MagicMock, url: str = URL, pages: int = 2
) -> None:
    """Await the /scrape callback the way discord.py would, minus the gateway."""
    callback = cast(ScrapeCallback, cog.scrape.callback)
    await callback(cog, interaction, url, pages)


def sent_reply(*, interaction: MagicMock) -> str:
    """The one reply, after checking it was ephemeral."""
    interaction.response.send_message.assert_awaited_once()
    args, kwargs = interaction.response.send_message.await_args
    assert kwargs["ephemeral"] is True
    content: str = args[0]
    return content


class TestScrape:
    async def test_refuses_other_users(
        self, cog: ScrapeCog, scrape_service_mock: AsyncMock, interaction: MagicMock
    ) -> None:
        interaction.user.id = OTHER_USER_ID

        await invoke_scrape(cog=cog, interaction=interaction)

        assert sent_reply(interaction=interaction) == NOT_OWNER_MESSAGE
        scrape_service_mock.start_scrape.assert_not_awaited()

    async def test_starts_scrape_and_replies_ephemerally(
        self, cog: ScrapeCog, scrape_service_mock: AsyncMock, interaction: MagicMock
    ) -> None:
        scrape_service_mock.start_scrape.return_value = ScrapeStarted(
            target_url=URL, pages=2, estimated_seconds=124.0
        )

        await invoke_scrape(cog=cog, interaction=interaction, url=URL, pages=2)

        scrape_service_mock.start_scrape.assert_awaited_once_with(
            url=URL, pages=2, channel_id=CHANNEL_ID
        )
        assert sent_reply(interaction=interaction) == (
            f"Scrape started: {URL}, 2 page(s), about 2 min."
            " The CSV will be posted in this channel."
        )

    async def test_estimate_is_at_least_one_minute(
        self, cog: ScrapeCog, scrape_service_mock: AsyncMock, interaction: MagicMock
    ) -> None:
        scrape_service_mock.start_scrape.return_value = ScrapeStarted(
            target_url=URL, pages=1, estimated_seconds=0.0
        )

        await invoke_scrape(cog=cog, interaction=interaction, pages=1)

        assert "1 page(s), about 1 min." in sent_reply(interaction=interaction)

    async def test_invalid_url_reply(
        self, cog: ScrapeCog, scrape_service_mock: AsyncMock, interaction: MagicMock
    ) -> None:
        scrape_service_mock.start_scrape.side_effect = InvalidScrapeUrlError(
            "detail pages are not supported"
        )

        await invoke_scrape(cog=cog, interaction=interaction)

        assert (
            sent_reply(interaction=interaction)
            == "Cannot scrape that URL: detail pages are not supported"
        )

    async def test_already_running_reply(
        self, cog: ScrapeCog, scrape_service_mock: AsyncMock, interaction: MagicMock
    ) -> None:
        scrape_service_mock.start_scrape.side_effect = ScrapeAlreadyRunningError(
            "a scrape is already running"
        )

        await invoke_scrape(cog=cog, interaction=interaction)

        assert sent_reply(interaction=interaction) == (
            "A scrape is already running. Wait for its CSV, then try again."
        )

    async def test_unexpected_error_reply_has_no_internals(
        self, cog: ScrapeCog, scrape_service_mock: AsyncMock, interaction: MagicMock
    ) -> None:
        scrape_service_mock.start_scrape.side_effect = RuntimeError("secret detail")

        await invoke_scrape(cog=cog, interaction=interaction)

        reply = sent_reply(interaction=interaction)
        assert reply == "Something went wrong. See the log."
        assert "secret detail" not in reply

    async def test_ping_still_answers_other_users(
        self, mocker: MockerFixture, interaction: MagicMock
    ) -> None:
        status_service_mock: AsyncMock = mocker.AsyncMock(spec=StatusService)
        status_service_mock.get_status.return_value = StatusReport(
            database_ok=True, migration_revision="0001"
        )
        interaction.user.id = OTHER_USER_ID
        status_cog = StatusCog(status_service=status_service_mock)

        await cast(PingCallback, status_cog.ping.callback)(status_cog, interaction)

        assert sent_reply(interaction=interaction).startswith("Pong!")
