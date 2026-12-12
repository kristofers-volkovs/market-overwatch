"""/overwatch as the owner sees it: invoking add and list, their texts, the tables."""

import re

from sqlalchemy import text

from scenarios.harness.app import ScenarioApp
from scenarios.harness.driver import DEFERRED_REPLY, MESSAGE_REPLY, BotMessage
from scenarios.harness.ids import CHANNEL_ID

ADD_LABEL = "Add"
DUPLICATE_TARGET_MESSAGE = "That target is already watched."
EMPTY_LIST_MESSAGE = "No overwatch targets. Add one with /overwatch add."
ADDED_TAIL = (
    ". A deep scan of up to 20 pages is queued; its data will be under /overwatch list."
)
OVERWATCH_VIDEO_CSV_FILENAME = re.compile(r"sslv-video-overwatch-\d{8}-\d{6}\.csv")
OVERWATCH_TABLES = ("overwatch_targets", "products", "snapshots", "reads", "scans")
CHANNEL_MESSAGES_PATH = f"/api/v10/channels/{CHANNEL_ID}/messages"


def target_added_message(*, parts: str) -> str:
    """The Add confirmation; `parts` the link, search and filters joined by `, `."""
    return f"Target added: {parts}{ADDED_TAIL}"


def list_heading(*, page: int, page_count: int) -> str:
    return f"Overwatch targets, page {page}/{page_count}"


async def invoke_overwatch_add(*, app: ScenarioApp, **options: str) -> BotMessage:
    """Invoke /overwatch add and read the message its deferred reply became."""
    reply = await app.discord.invoke("overwatch add", **options)
    assert (reply.type, reply.ephemeral) == (DEFERRED_REPLY, True), options
    return await app.discord.wait_for_original_response(reply=reply)


async def invoke_overwatch_list(*, app: ScenarioApp) -> BotMessage:
    """Invoke /overwatch list; the ephemeral message it sent."""
    reply = await app.discord.invoke("overwatch list")
    assert (reply.type, reply.ephemeral) == (MESSAGE_REPLY, True)
    return app.discord.message_sent(reply=reply)


async def table_counts(*, app: ScenarioApp) -> dict[str, int]:
    """Row count of each table /overwatch writes, by table name."""
    async with app.session_factory() as session:
        return {
            table: int(await session.scalar(text(f"SELECT count(*) FROM {table}")) or 0)
            for table in OVERWATCH_TABLES
        }


def channel_messages_posted(*, app: ScenarioApp) -> int:
    """How many messages the bot has posted in the scenario channel so far."""
    return sum(
        1
        for request in app.server.requests
        if request.method == "POST" and request.path == CHANNEL_MESSAGES_PATH
    )
