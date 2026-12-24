"""/overwatch as the owner sees it: invoking add and list, their texts, the tables."""

import re

from sqlalchemy import text

from scenarios.harness.app import ScenarioApp
from scenarios.harness.driver import DEFERRED_REPLY, MESSAGE_REPLY, BotMessage

ADD_LABEL = "Add"
DUPLICATE_TARGET_MESSAGE = "That target is already watched."
EMPTY_LIST_MESSAGE = "No overwatch targets. Add one with /overwatch add."
OVERWATCH_VIDEO_CSV_FILENAME = re.compile(r"sslv-video-overwatch-\d{8}-\d{6}\.csv")
OVERWATCH_TABLES = ("overwatch_targets", "products", "snapshots", "reads", "scans")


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
