import logging
from datetime import datetime, timedelta

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.app import ErrorService, LogCleaner, SettingKey, SettingsService
from src.db import LogRepository, StoredLogRecord
from tests.app.conftest import table_rows
from tests.conftest import FIXED_NOW


@pytest.fixture
def log_cleaner(
    session_factory: async_sessionmaker[AsyncSession],
    settings_service: SettingsService,
    error_service: ErrorService,
) -> LogCleaner:
    return LogCleaner(
        session_factory=session_factory,
        settings_service=settings_service,
        log_repository=LogRepository(),
        error_service=error_service,
        now=lambda: FIXED_NOW,
    )


async def add_log_record(*, session: AsyncSession, created_at: datetime) -> None:
    session.add(
        StoredLogRecord(
            created_at=created_at,
            level="INFO",
            logger="application",
            location="file.py:1",
            message=str((FIXED_NOW - created_at).days),
        )
    )
    await session.flush()


async def test_only_records_past_the_retention_of_now_are_deleted(
    log_cleaner: LogCleaner,
    settings_service: SettingsService,
    session: AsyncSession,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)
    for age in (0, 29, 30, 31, 90, 91):
        await add_log_record(session=session, created_at=FIXED_NOW - timedelta(age))

    async def days_left() -> list[str]:
        rows = await table_rows(session=session, table=StoredLogRecord.__table__)
        return [row["message"] for row in rows]

    await log_cleaner.delete_old_records()
    assert await days_left() == ["0", "29", "30", "31", "90"]

    await settings_service.edit(key=SettingKey.LOG_RETENTION, text="30d")
    await log_cleaner.delete_old_records()
    assert await days_left() == ["0", "29", "30"]
    assert [message for message in caplog.messages if "deleted" in message] == [
        "Log records older than 90 days deleted: 1",
        "Log records older than 30 days deleted: 2",
    ]
