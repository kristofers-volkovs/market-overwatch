import asyncio
import logging
from datetime import timedelta
from unittest.mock import AsyncMock

import pytest
from pytest_mock import MockerFixture
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.app import ErrorService, LogCleaner, SettingKey, SettingsService
from src.db import LogRepository, StoredLogRecord
from src.db.repositories.protocols import LogRepositoryProtocol
from tests.app.conftest import read_log_messages
from tests.conftest import FIXED_NOW


async def test_only_records_past_the_retention_of_now_are_deleted(
    session_factory: async_sessionmaker[AsyncSession],
    settings_service: SettingsService,
    error_service: ErrorService,
    session: AsyncSession,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)
    log_cleaner = LogCleaner(
        session_factory=session_factory,
        settings_service=settings_service,
        log_repository=LogRepository(),
        error_service=error_service,
        now=lambda: FIXED_NOW,
    )
    session.add_all(
        StoredLogRecord(
            created_at=FIXED_NOW - timedelta(days=age),
            level="INFO",
            logger="application",
            location="file.py:1",
            message=f"{age} days old",
        )
        for age in (29, 30, 31, 90, 91)
    )
    await session.flush()

    await log_cleaner.delete_old_records()
    assert await read_log_messages(session) == [
        "29 days old",
        "30 days old",
        "31 days old",
        "90 days old",
    ]

    await settings_service.edit(key=SettingKey.LOG_RETENTION, text="30d")
    await log_cleaner.delete_old_records()
    assert await read_log_messages(session) == ["29 days old", "30 days old"]
    assert [message for message in caplog.messages if "deleted" in message] == [
        "Log records older than 90 days deleted: 1",
        "Log records older than 30 days deleted: 2",
    ]


async def test_it_cleans_again_after_its_pause(
    session_factory: async_sessionmaker[AsyncSession],
    settings_service: SettingsService,
    error_service: ErrorService,
    mocker: MockerFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("src.app.log_cleaner.SECONDS_BETWEEN_CLEANINGS", 0)
    second_cleaning = asyncio.Event()
    log_repository: AsyncMock = mocker.AsyncMock(spec=LogRepositoryProtocol)

    async def delete_nothing(**_: object) -> int:
        if log_repository.delete_older_than.await_count == 2:
            second_cleaning.set()
            await asyncio.Event().wait()
        return 0

    log_repository.delete_older_than.side_effect = delete_nothing
    log_cleaner = LogCleaner(
        session_factory=session_factory,
        settings_service=settings_service,
        log_repository=log_repository,
        error_service=error_service,
    )

    async with log_cleaner.running():
        await asyncio.wait_for(second_cleaning.wait(), timeout=1)
