"""Saved errors."""

from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.models import StoredError
from src.db.repositories.base import BaseRepository


class ErrorRepository(BaseRepository[StoredError, UUID]):
    _model = StoredError

    async def count_for_scan(self, *, session: AsyncSession, scan_id: int) -> int:
        statement = select(func.count()).where(StoredError.scan_id == scan_id)
        return (await session.scalars(statement)).one()

    async def list_for_scan(
        self, *, session: AsyncSession, scan_id: int, offset: int, limit: int
    ) -> list[StoredError]:
        """In the order they happened."""
        statement = (
            select(StoredError)
            .where(StoredError.scan_id == scan_id)
            .order_by(StoredError.created_at, StoredError.id)
            .offset(offset)
            .limit(limit)
        )
        return list((await session.scalars(statement)).all())
