"""/overwatch as the owner sees it: its texts, the tables it writes."""

import re

from sqlalchemy import text

from scenarios.harness.legacy.app import ScenarioApp

ADD_LABEL = "Add"
DUPLICATE_TARGET_MESSAGE = "That target is already watched."
EMPTY_LIST_MESSAGE = "No overwatch targets. Add one with /overwatch add."
OVERWATCH_VIDEO_CSV_FILENAME = re.compile(r"sslv-video-overwatch-\d{8}-\d{6}\.csv")
OVERWATCH_TABLES = ("overwatch_targets", "products", "snapshots", "reads", "scans")


async def table_counts(*, app: ScenarioApp) -> dict[str, int]:
    """Row count of each table /overwatch writes, by table name."""
    async with app.session_factory() as session:
        return {
            table: int(await session.scalar(text(f"SELECT count(*) FROM {table}")) or 0)
            for table in OVERWATCH_TABLES
        }
