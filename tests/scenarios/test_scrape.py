import csv
import io
import re
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

import pytest
from selectolax.lexbor import LexborHTMLParser
from sqlalchemy import text

from tests.scenarios.harness import ChannelMessage, ScenarioApp, step
from tests.scenarios.harness.ids import OTHER_USER_ID

pytestmark = pytest.mark.scenario

FIXTURES_DIRECTORY = Path(__file__).resolve().parents[1] / "scrapers/sslv/fixtures"
SSLV_ORIGIN = "https://www.ss.lv"
LIST_URL = "https://www.ss.lv/lv/electronics/computers/completing-pc/video/sell/"
DETAIL_URL_PREFIX = "https://www.ss.lv/msg/lv/"
PASTED_URL = "https://www.ss.lv/lv/electronics/computers/completing-pc/video/today-5/buy/page2.html"
SEARCH_URL = "https://www.ss.lv/lv/search-result/?q=rtx"
FOREIGN_URL = "https://example.com/lv/x/"
UNSERVED_LIST_URL = "https://www.ss.lv/lv/transport/cars/sell/"
CATEGORY_PATH = "electronics/computers/completing-pc/video"
CSV_FIXED_COLUMNS = [
    "source",
    "source_id",
    "url",
    "category_path",
    "title",
    "price",
    "currency",
    "scraped_at",
]
DETAIL_FIELD_COLUMNS = [
    "Marka",
    "Atmiņas apjoms, Mb",
    "Slots",
    "Stāvoklis",
    "Vieta",
    "Datums",
]
REMOVED_DESCRIPTION = b"Description removed from fixture."
CSV_FILENAME = re.compile(r"sslv-video-\d{8}-\d{6}\.csv")
AD_ROW_ID = re.compile(r"tr_(\d+)")


@dataclass(frozen=True, slots=True, kw_only=True)
class FixtureAd:
    source_id: str
    url: str
    title: str


def read_fixture(name: str) -> str:
    return (FIXTURES_DIRECTORY / name).read_text(encoding="utf-8")


def fixture_list_rows(*, html: str) -> tuple[list[FixtureAd], int]:
    """The ad rows of a saved list page, read without the parser under test,
    and how many other `tr_` rows (banners) the page has."""
    ads: list[FixtureAd] = []
    other_rows = 0
    for row in LexborHTMLParser(html).css("tr[id^=tr_]"):
        id_match = AD_ROW_ID.fullmatch(row.attributes.get("id") or "")
        title_link = row.css_first("a.am")
        if id_match is None or title_link is None:
            other_rows += 1
            continue
        ads.append(
            FixtureAd(
                source_id=id_match.group(1),
                url=SSLV_ORIGIN + (title_link.attributes.get("href") or ""),
                # Same text the list parser yields: whitespace runs collapsed to one space.
                title=" ".join(title_link.text(separator=" ", strip=True).split()),
            )
        )
    return ads, other_rows


LIST_HTML = read_fixture("video_list.html")
DETAIL_HTML = read_fixture("video_detail.html")
FIXTURE_ADS, BANNER_ROW_COUNT = fixture_list_rows(html=LIST_HTML)
ROW_COUNT = len(FIXTURE_ADS)
FAILING_DETAIL_URL = FIXTURE_ADS[1].url
FETCHED_ADS = [ad for ad in FIXTURE_ADS if ad.url != FAILING_DETAIL_URL]
DETAIL_FAILURE_LINE = f"- SslvError: HTTP 404 | url={FAILING_DETAIL_URL}"


def summary_line(*, opening: str, errors: int) -> re.Pattern[str]:
    """The first summary line after reading page 1 of the video list only.

    Banner rows count as rows seen and as skipped `not_an_ad`.
    """
    return re.compile(
        re.escape(
            f"{opening} {LIST_URL} | pages 1"
            f" | rows {ROW_COUNT + BANNER_ROW_COUNT}"
            f" | products {ROW_COUNT - 1}"
            f" | skipped {BANNER_ROW_COUNT} (not_an_ad {BANNER_ROW_COUNT})"
            f" | errors {errors} | "
        )
        + r"\d+ s"
    )


def csv_rows(*, message: ChannelMessage) -> list[dict[str, str]]:
    [csv_bytes] = message.files.values()
    return list(csv.DictReader(io.StringIO(csv_bytes.decode("utf-8"))))


async def test_scrape_to_csv(app: ScenarioApp) -> None:
    """
    1. Boot: /ping and /scrape are registered with their options.
    2. Another user is refused /scrape but /ping still answers.
    3. A detail URL, a search URL and a foreign URL are refused at once, without
       touching ss.lv.
    4. With ss.lv paused, a pasted URL in another shape (period, buy, page 2)
       starts a scrape of the category's sell list, 1 page.
    5. A second /scrape is refused while the first runs.
    6. ss.lv resumes; the summary and CSV arrive as a channel message. One
       detail page fails with 404: it is reported and its row left out.
    7. ss.lv saw the list page once, then each row's detail page in list
       order; no cookie sent, the settings' User-Agent on every request.
    8. Nothing personal in the CSV, nothing stored in the database.
    9. With 20 pages asked and page 2 failing, the result is partial: page 1's
       rows still arrive as a CSV, and page 3 is never requested. Every list
       page is read before any detail page.
    10. The one-scrape guard is free again: a scrape of an unserved category is
        accepted and reports its failure without a file.
    """
    app.sslv.serve(url=LIST_URL, html=LIST_HTML)
    app.sslv.serve_prefix(url_prefix=DETAIL_URL_PREFIX, html=DETAIL_HTML)
    app.sslv.fail(url=FAILING_DETAIL_URL, status_code=404)

    with step("1. boot: /ping and /scrape registered, /scrape takes url and pages"):
        commands = {
            command["name"]: command for command in app.discord.registered_commands
        }
        assert list(commands) == ["ping", "scrape"]
        assert [
            (
                option["name"],
                option["type"],
                option["required"],
                option.get("min_value"),
                option.get("max_value"),
            )
            for option in commands["scrape"]["options"]
        ] == [("url", 3, True, None, None), ("pages", 4, False, 1, 20)]

    with step("2. another user is refused /scrape, /ping still answers"):
        refused = await app.discord.invoke_as(OTHER_USER_ID, "scrape", url=LIST_URL)
        assert refused.ephemeral is True
        assert refused.content == "This bot answers only its owner."
        ping = await app.discord.invoke_as(OTHER_USER_ID, "ping")
        assert ping.content is not None
        assert ping.content.startswith("Pong!")

    with step("3. a detail, a search and a foreign URL are refused at once"):
        for bad_url in (FIXTURE_ADS[0].url, SEARCH_URL, FOREIGN_URL):
            reply = await app.discord.invoke("scrape", url=bad_url)
            assert reply.ephemeral is True, bad_url
            assert reply.content is not None, bad_url
            assert reply.content.startswith("Cannot scrape that URL:"), reply.content
        assert app.sslv.requests == []

    with step("4. a pasted URL in another shape starts a scrape of the sell list"):
        app.sslv.pause()
        started = await app.discord.invoke("scrape", url=PASTED_URL)
        assert started.ephemeral is True
        assert started.content == (
            f"Scrape started: {LIST_URL}, 1 page(s), about 1 min."
            " The CSV will be posted in this channel."
        )

    with step("5. a second /scrape is refused while the first runs"):
        busy = await app.discord.invoke("scrape", url=LIST_URL)
        assert busy.ephemeral is True
        assert busy.content == (
            "A scrape is already running. Wait for its CSV, then try again."
        )

    with step("6. the summary and CSV arrive as a channel message"):
        app.sslv.resume()
        message = await app.discord.wait_for_channel_message()
        first_line, *error_lines = message.content.splitlines()
        assert summary_line(opening="Scrape finished:", errors=1).fullmatch(
            first_line
        ), first_line
        assert [line[: len(DETAIL_FAILURE_LINE)] for line in error_lines] == [
            DETAIL_FAILURE_LINE
        ]
        [filename] = message.files
        assert CSV_FILENAME.fullmatch(filename), filename
        [csv_bytes] = message.files.values()
        header = next(csv.reader(io.StringIO(csv_bytes.decode("utf-8"))))
        assert header[: len(CSV_FIXED_COLUMNS)] == CSV_FIXED_COLUMNS
        for column in DETAIL_FIELD_COLUMNS:
            assert column in header, column
        rows = csv_rows(message=message)
        assert len(rows) == ROW_COUNT - 1
        for row in rows:
            assert row["source"] == "sslv"
            assert row["category_path"] == CATEGORY_PATH
            assert Decimal(row["price"]) > 0, row["price"]
            assert row["currency"] == "EUR"
        assert [row["source_id"] for row in rows] == [
            ad.source_id for ad in FETCHED_ADS
        ]
        assert [row["url"] for row in rows] == [ad.url for ad in FETCHED_ADS]
        assert rows[0]["title"] == FIXTURE_ADS[0].title
        await app.wait_for_scrape_to_end()

    with step("7. ss.lv was used politely"):
        assert [str(request.url) for request in app.sslv.requests] == [
            LIST_URL,
            *(ad.url for ad in FIXTURE_ADS),
        ]
        for request in app.sslv.requests:
            assert "cookie" not in request.headers, request.url
            assert request.headers["user-agent"] == app.settings.SSLV_USER_AGENT

    with step("8. nothing personal in the CSV, nothing stored"):
        assert REMOVED_DESCRIPTION in DETAIL_HTML.encode("utf-8")
        assert REMOVED_DESCRIPTION not in csv_bytes
        async with app.session_factory() as session:
            tables = await session.scalars(
                text(
                    "SELECT table_name FROM information_schema.tables"
                    " WHERE table_schema = 'public'"
                )
            )
            assert list(tables) == ["alembic_version"]

    with step("9. a failed list page gives a partial result"):
        app.sslv.fail(url=LIST_URL + "page2.html", status_code=404)
        requests_before = len(app.sslv.requests)
        started = await app.discord.invoke("scrape", url=LIST_URL, pages=20)
        assert started.content is not None
        assert ", 20 page(s), " in started.content, started.content
        message = await app.discord.wait_for_channel_message()
        first_line, *error_lines = message.content.splitlines()
        assert summary_line(
            opening="Scrape stopped early (a list page failed):", errors=2
        ).fullmatch(first_line), first_line
        assert error_lines[0].startswith(
            f"- SslvError: HTTP 404 | url={LIST_URL}page2.html"
        ), error_lines
        assert error_lines[1].startswith(DETAIL_FAILURE_LINE), error_lines
        assert len(csv_rows(message=message)) == ROW_COUNT - 1
        await app.wait_for_scrape_to_end()
        assert [
            str(request.url) for request in app.sslv.requests[requests_before:]
        ] == [
            LIST_URL,
            LIST_URL + "page2.html",
            *(ad.url for ad in FIXTURE_ADS),
        ]

    with step("10. the guard is free again"):
        requests_before = len(app.sslv.requests)
        started = await app.discord.invoke("scrape", url=UNSERVED_LIST_URL)
        assert started.content is not None
        assert started.content.startswith(f"Scrape started: {UNSERVED_LIST_URL}, ")
        message = await app.discord.wait_for_channel_message()
        assert message.files == {}
        assert "| products 0 |" in message.content, message.content
        assert "| errors 1 |" in message.content, message.content
        assert [
            str(request.url) for request in app.sslv.requests[requests_before:]
        ] == [UNSERVED_LIST_URL]
        await app.wait_for_scrape_to_end()
