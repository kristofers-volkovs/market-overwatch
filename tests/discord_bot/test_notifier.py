from unittest.mock import MagicMock

import discord
import pytest
from pytest_mock import MockerFixture

from src.app import CsvFile, ScrapeStats
from src.discord_bot.notifier import (
    MAX_ERROR_LINE_LENGTH,
    ChannelNotifier,
    format_scrape_summary,
)

TARGET_URL = "https://www.ss.lv/lv/electronics/computers/completing-pc/video/sell/"
CHANNEL_ID = 3003
DISCORD_MESSAGE_LIMIT = 2000


def build_stats(
    *,
    target_url: str = TARGET_URL,
    skipped_rows: dict[str, int] | None = None,
    errors: tuple[str, ...] = (),
    partial: bool = False,
    search: str = "",
    filter_lines: tuple[str, ...] = (),
) -> ScrapeStats:
    return ScrapeStats(
        target_url=target_url,
        pages_read=1,
        rows_seen=30,
        products_fetched=30,
        skipped_rows=skipped_rows or {},
        errors=errors,
        elapsed_seconds=64.2,
        partial=partial,
        search=search,
        filter_lines=filter_lines,
    )


@pytest.fixture
def channel(mocker: MockerFixture) -> MagicMock:
    mock: MagicMock = mocker.MagicMock(spec=discord.PartialMessageable)
    mock.send = mocker.AsyncMock()
    return mock


@pytest.fixture
def client(mocker: MockerFixture, channel: MagicMock) -> MagicMock:
    mock: MagicMock = mocker.MagicMock(spec=discord.Client)
    mock.get_partial_messageable.return_value = channel
    return mock


@pytest.fixture
def notifier(client: MagicMock) -> ChannelNotifier:
    bound = ChannelNotifier()
    bound.bind(client=client)
    return bound


class TestFormatScrapeSummary:
    def test_clean_result(self) -> None:
        assert format_scrape_summary(stats=build_stats()) == (
            f"Scrape finished: {TARGET_URL} | pages 1 | rows 30 | products 30"
            " | skipped 0 | errors 0 | 64 s"
        )

    def test_lists_filters_after_the_target(self) -> None:
        summary = format_scrape_summary(
            stats=build_stats(filter_lines=("Cena: max 300", "Stāv.: lietota"))
        )

        assert summary == (
            f"Scrape finished: {TARGET_URL} | filters Cena: max 300, Stāv.: lietota"
            " | pages 1 | rows 30 | products 30 | skipped 0 | errors 0 | 64 s"
        )

    def test_lists_search_words_as_typed(self) -> None:
        summary = format_scrape_summary(stats=build_stats(search="spēļu & co"))

        assert summary.startswith(
            f"Scrape finished: {TARGET_URL} | search spēļu & co | pages 1 |"
        )

    def test_many_long_filters_stay_within_discord_limit(self) -> None:
        filter_lines = tuple(f"Field {index}: " + "x" * 200 for index in range(25))

        summary = format_scrape_summary(
            stats=build_stats(
                target_url=TARGET_URL + "a/" * 1000,
                search="w" * 1500,
                filter_lines=filter_lines,
                errors=tuple("x" * 500 for _ in range(40)),
            )
        )

        assert len(summary) <= DISCORD_MESSAGE_LIMIT
        assert summary.splitlines()[0].endswith("| errors 40 | 64 s")

    def test_lists_skip_reasons(self) -> None:
        summary = format_scrape_summary(
            stats=build_stats(skipped_rows={"no_price": 2, "not_an_ad": 1})
        )

        assert "skipped 3 (no_price 2, not_an_ad 1)" in summary

    def test_partial_result_says_it_stopped_early(self) -> None:
        summary = format_scrape_summary(stats=build_stats(partial=True))

        assert summary.startswith(
            f"Scrape stopped early (a list page failed): {TARGET_URL} |"
        )

    def test_lists_errors_one_per_line(self) -> None:
        errors = ("SslvError: HTTP 404 | url=https://www.ss.lv/msg/a.html",)

        summary = format_scrape_summary(stats=build_stats(errors=errors))

        assert summary.splitlines()[1:] == [f"- {errors[0]}"]

    def test_summary_stays_within_discord_limit(self) -> None:
        errors = tuple(f"{index:03d}" + "x" * 497 for index in range(40))
        long_target_url = TARGET_URL + "a/" * 1000

        summary = format_scrape_summary(
            stats=build_stats(
                target_url=long_target_url,
                skipped_rows={"no_price": 2, "not_an_ad": 1},
                errors=errors,
                partial=True,
            )
        )

        lines = summary.splitlines()
        error_lines = lines[1:-1]
        assert len(summary) <= DISCORD_MESSAGE_LIMIT
        assert len(error_lines) == 5
        assert all(line.startswith("- 00") for line in error_lines)
        assert all(
            len(line) == len("- ") + MAX_ERROR_LINE_LENGTH for line in error_lines
        )
        assert lines[-1] == "- and 35 more"


class TestChannelNotifier:
    async def test_scrape_finished_sends_summary_with_file(
        self, notifier: ChannelNotifier, client: MagicMock, channel: MagicMock
    ) -> None:
        csv_file = CsvFile(filename="sslv-video-20261129-120000.csv", content=b"a,b\n")
        stats = build_stats()

        await notifier.scrape_finished(
            channel_id=CHANNEL_ID, stats=stats, csv_file=csv_file
        )

        client.get_partial_messageable.assert_called_once_with(CHANNEL_ID)
        channel.send.assert_awaited_once()
        args, kwargs = channel.send.await_args
        assert args == (format_scrape_summary(stats=stats),)
        assert kwargs["suppress_embeds"] is True
        sent_file = kwargs["file"]
        assert isinstance(sent_file, discord.File)
        assert sent_file.filename == csv_file.filename
        assert sent_file.fp.read() == csv_file.content

    async def test_scrape_finished_without_file_sends_only_text(
        self, notifier: ChannelNotifier, channel: MagicMock
    ) -> None:
        stats = build_stats()

        await notifier.scrape_finished(
            channel_id=CHANNEL_ID, stats=stats, csv_file=None
        )

        channel.send.assert_awaited_once_with(
            format_scrape_summary(stats=stats), suppress_embeds=True
        )

    async def test_scrape_finished_says_when_the_csv_could_not_be_attached(
        self, notifier: ChannelNotifier, channel: MagicMock
    ) -> None:
        stats = build_stats(errors=("SslvError: HTTP 404",))

        await notifier.scrape_finished(
            channel_id=CHANNEL_ID, stats=stats, csv_file=None, csv_attach_failed=True
        )

        channel.send.assert_awaited_once_with(
            f"{format_scrape_summary(stats=stats)}\n"
            "The CSV could not be attached. See the log.",
            suppress_embeds=True,
        )

    async def test_scrape_failed_sends_failure_message(
        self, notifier: ChannelNotifier, client: MagicMock, channel: MagicMock
    ) -> None:
        await notifier.scrape_failed(channel_id=CHANNEL_ID)

        client.get_partial_messageable.assert_called_once_with(CHANNEL_ID)
        channel.send.assert_awaited_once_with(
            "The scrape failed unexpectedly. See the log.", suppress_embeds=True
        )

    async def test_unbound_notifier_raises_a_clear_error(self) -> None:
        with pytest.raises(RuntimeError, match="bind"):
            await ChannelNotifier().scrape_failed(channel_id=CHANNEL_ID)
