"""/scrape as the owner sees it: its texts, its CSV."""

import csv
import io
import re

from scenarios.harness.app import ScenarioApp
from scenarios.harness.discord.owner import ShownMessage
from scenarios.harness.discord.server import DEFER_MESSAGE
from scenarios.harness.sslv_pages import LIST_URL

START_LABEL = "Start"
NO_FILTERS_PROMPT = f"Filters for <{LIST_URL}>, 1 page(s)\nNo filters yet."
STARTED_TAIL = ", 1 page(s), about 1 min. The CSV will be posted in this channel."
VIDEO_CSV_FILENAME = re.compile(r"sslv-video-\d{8}-\d{6}\.csv")
SEARCH_CSV_FILENAME = re.compile(r"sslv-search-\d{8}-\d{6}\.csv")
COMMON_COLUMNS = [
    "source",
    "source_id",
    "url",
    "category_path",
    "title",
    "description",
    "price",
    "currency",
    "scraped_at",
    "posted_at",
    "location",
]
VIDEO_CARD_COLUMNS = ["brand", "model", "memory_mb", "slot", "condition"]


async def run_scrape(*, app: ScenarioApp, **options: str | int) -> ShownMessage:
    """Type /scrape; the ephemeral message its deferred reply became.

    Every /scrape defers, refused ones too: it may have to read ss.lv first.
    """
    reply = await app.discord.command("scrape", **options)
    assert (app.server.last_callback_type, reply.ephemeral) == (DEFER_MESSAGE, True), (
        options
    )
    return reply


def csv_rows(*, message: ShownMessage) -> list[dict[str, str]]:
    [csv_bytes] = message.files.values()
    return list(csv.DictReader(io.StringIO(csv_bytes.decode("utf-8"))))


def csv_header(*, message: ShownMessage) -> list[str]:
    [csv_bytes] = message.files.values()
    return next(csv.reader(io.StringIO(csv_bytes.decode("utf-8"))))
