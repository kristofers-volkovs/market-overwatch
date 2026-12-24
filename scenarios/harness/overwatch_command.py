"""/overwatch as the owner sees it: its texts, its replies, the tables it writes."""

import re

from sqlalchemy import text

from scenarios.harness.app import ScenarioApp
from scenarios.harness.discord.owner import ShownMessage, require_edited_in_place
from scenarios.harness.discord.server import (
    DEFER_MESSAGE,
    SEND_MESSAGE,
    UPDATE_MESSAGE,
)

ADD_LABEL = "Add"
DUPLICATE_TARGET_MESSAGE = "That target is already watched."
EMPTY_LIST_MESSAGE = "No overwatch targets. Add one with /overwatch add."
OVERWATCH_VIDEO_CSV_FILENAME = re.compile(r"sslv-video-overwatch-\d{8}-\d{6}\.csv")
OVERWATCH_TABLES = ("overwatch_targets", "products", "snapshots", "reads", "scans")


async def run_overwatch_add(*, app: ScenarioApp, **options: str) -> ShownMessage:
    """Type /overwatch add; the ephemeral message its deferred reply became."""
    reply = await app.discord.command("overwatch add", **options)
    assert (last_callback_type(app=app), reply.ephemeral) == (DEFER_MESSAGE, True)
    return reply


async def run_overwatch_list(*, app: ScenarioApp) -> ShownMessage:
    """Type /overwatch list; the ephemeral message it sent."""
    reply = await app.discord.command("overwatch list")
    assert (last_callback_type(app=app), reply.ephemeral) == (SEND_MESSAGE, True)
    return reply


async def click_to_redraw(
    *, app: ScenarioApp, message: ShownMessage, label: str
) -> None:
    """Click a button whose answer is to edit its own message at once."""
    answer = await message.click(label=label)
    require_edited_in_place(message=message, answer=answer)
    assert last_callback_type(app=app) == UPDATE_MESSAGE, label


def last_callback_type(*, app: ScenarioApp) -> int:
    """How the bot last answered an interaction, which the page does not always show."""
    callbacks = [
        request for request in app.server.requests if request.path.endswith("/callback")
    ]
    callback_type: int = callbacks[-1].body["type"]
    return callback_type


async def table_counts(*, app: ScenarioApp) -> dict[str, int]:
    """Row count of each table /overwatch writes, by table name."""
    async with app.session_factory() as session:
        return {
            table: int(await session.scalar(text(f"SELECT count(*) FROM {table}")) or 0)
            for table in OVERWATCH_TABLES
        }
