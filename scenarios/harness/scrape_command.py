"""/scrape as the owner sees it: invoking it, its texts, its CSV."""

import csv
import io
import re

from scenarios.harness.app import ScenarioApp
from scenarios.harness.driver import BotMessage
from scenarios.harness.fake_discord import ChannelMessage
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


async def invoke_scrape(*, app: ScenarioApp, **options: str | int) -> BotMessage:
    """Invoke /scrape and read the message its deferred reply became."""
    reply = await app.discord.invoke("scrape", **options)
    assert reply.ephemeral is True, options
    return await app.discord.wait_for_original_response(reply=reply)


def csv_rows(*, message: ChannelMessage) -> list[dict[str, str]]:
    [csv_bytes] = message.files.values()
    return list(csv.DictReader(io.StringIO(csv_bytes.decode("utf-8"))))


def csv_header(*, message: ChannelMessage) -> list[str]:
    [csv_bytes] = message.files.values()
    return next(csv.reader(io.StringIO(csv_bytes.decode("utf-8"))))
