"""Saved log records."""

from collections.abc import Sequence
from datetime import datetime
from typing import Any, cast

from sqlalchemy import CursorResult, delete
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.models import StoredLogRecord
from src.db.repositories.base import BaseRepository


class LogRepository(BaseRepository[StoredLogRecord]):
    _model = StoredLogRecord

    def add_all(
        self, *, session: AsyncSession, records: Sequence[StoredLogRecord]
    ) -> None:
        session.add_all(records)

    async def delete_older_than(
        self, *, session: AsyncSession, created_before: datetime
    ) -> int:
        """How many there were."""
        result = await session.execute(
            delete(StoredLogRecord).where(StoredLogRecord.created_at < created_before)
        )
        return cast(CursorResult[Any], result).rowcount
