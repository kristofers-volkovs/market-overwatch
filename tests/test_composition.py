import asyncio
import logging
from collections.abc import AsyncIterator

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from scenarios.harness.database import drop_database, recreate_database
from src.composition import build_app
from src.configs import Settings
from src.db import build_engine, run_migrations

# One that stopped while it ran, one that still waited, one that had ended.
SCANS_LEFT_BEHIND = """
INSERT INTO scans (label, kind, status, stats, finished_at)
VALUES ('{}', 'deep', 'running', '{}', NULL),
       ('{}', 'deep', 'queued', '{}', NULL),
       ('{}', 'deep', 'finished', '{}', now())
"""

OLD_AND_YOUNG_LOG_RECORD = """
INSERT INTO logs (created_at, level, logger, location, message)
VALUES (now() - interval '91 days', 'INFO', 'application', 'file.py:1', 'old'),
       (now() - interval '89 days', 'INFO', 'application', 'file.py:1', 'young')
"""


@pytest.fixture
def startup_settings(settings: Settings) -> Settings:
    return settings.model_copy(update={"POSTGRES_DB": "market_overwatch_startup_test"})


@pytest.fixture
async def startup_engine(startup_settings: Settings) -> AsyncIterator[AsyncEngine]:
    """On a migrated database of its own, as an earlier run would have left it."""
    await recreate_database(settings=startup_settings)
    engine = build_engine(settings=startup_settings)
    try:
        await run_migrations(engine=engine)
        yield engine
    finally:
        await engine.dispose()
        await drop_database(settings=startup_settings)


class FirstRecord(logging.Handler):
    """Tells when the logger it is put on has logged."""

    def __init__(self) -> None:
        super().__init__()
        self.logged = asyncio.Event()

    def emit(self, _record: logging.LogRecord) -> None:
        self.logged.set()


async def text_column(*, engine: AsyncEngine, query: str) -> list[str]:
    async with engine.connect() as connection:
        return list(await connection.scalars(text(query)))


async def test_start_marks_the_scans_of_the_last_run_interrupted(
    startup_settings: Settings, startup_engine: AsyncEngine
) -> None:
    async with startup_engine.begin() as connection:
        await connection.execute(text(SCANS_LEFT_BEHIND))

    async with build_app(settings=startup_settings):
        statuses = await text_column(
            engine=startup_engine, query="SELECT status FROM scans ORDER BY id"
        )

    assert statuses == ["interrupted", "interrupted", "finished"]


async def test_the_log_is_saved_to_its_last_line_and_old_records_go(
    startup_settings: Settings,
    startup_engine: AsyncEngine,
    caplog: pytest.LogCaptureFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    caplog.set_level(logging.INFO)
    async with startup_engine.begin() as connection:
        await connection.execute(text(SCANS_LEFT_BEHIND))
        await connection.execute(text(OLD_AND_YOUNG_LOG_RECORD))

    cleaned = FirstRecord()
    monkeypatch.setattr(logging.getLogger("src.app.log_cleaner"), "handlers", [cleaned])

    async with build_app(settings=startup_settings):
        await asyncio.wait_for(cleaned.logged.wait(), timeout=5)
        logging.getLogger("application").info("the last line")

    assert await text_column(
        engine=startup_engine, query="SELECT message FROM logs ORDER BY id"
    ) == [
        "young",
        "Scans interrupted by the last stop: 2",
        "Application wired",
        "Log records older than 90 days deleted: 1",
        "the last line",
    ]
