"""Watched targets."""

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.exceptions import StorageError
from src.db.models import OverwatchTarget
from src.db.repositories.base import BaseRepository


class OverwatchTargetRepository(BaseRepository[OverwatchTarget]):
    _model = OverwatchTarget

    async def list_active(self, *, session: AsyncSession) -> list[OverwatchTarget]:
        """Targets not deleted, oldest first."""
        statement = (
            select(OverwatchTarget)
            .where(OverwatchTarget.is_deleted.is_(False))
            .order_by(OverwatchTarget.created_at, OverwatchTarget.id)
        )
        return list((await session.scalars(statement)).all())

    async def get_active(
        self, *, session: AsyncSession, target_id: int
    ) -> OverwatchTarget | None:
        """The target; None when it is unknown or deleted."""
        target = await self.get_by_id(session=session, row_id=target_id)
        return None if target is None or target.is_deleted else target

    async def mark_deleted(
        self, *, session: AsyncSession, target: OverwatchTarget, deleted_at: datetime
    ) -> None:
        if target.is_deleted:
            raise StorageError(f"Overwatch target {target.id} is already deleted")
        target.is_deleted = True
        target.deleted_at = deleted_at
        await session.flush()
