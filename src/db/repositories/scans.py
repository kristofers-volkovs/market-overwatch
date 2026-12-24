"""Scans of targets."""

from collections.abc import Sequence
from datetime import datetime
from typing import Any, cast

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.exceptions import StorageError
from src.db.models import Scan, ScanStatus
from src.db.repositories.base import BaseRepository


class ScanRepository(BaseRepository[Scan]):
    _model = Scan

    async def complete(
        self,
        *,
        session: AsyncSession,
        scan: Scan,
        status: ScanStatus,
        stats: dict[str, Any],
        finished_at: datetime,
    ) -> None:
        if scan.status != ScanStatus.RUNNING:
            raise StorageError(f"Scan {scan.id} is {scan.status}, not running")
        scan.status = status
        scan.stats = stats
        scan.finished_at = finished_at
        await session.flush()

    async def last_finished_at_by_target(
        self, *, session: AsyncSession, target_ids: Sequence[int]
    ) -> dict[int, datetime]:
        """Latest finish over each target's scans, any status; a target with none finished is absent."""
        statement = (
            select(Scan.target_id, func.max(Scan.finished_at))
            .where(Scan.target_id.in_(target_ids), Scan.finished_at.is_not(None))
            .group_by(Scan.target_id)
        )
        rows = (await session.execute(statement)).all()
        # The filters leave no scan without a target and no group without a finish.
        return dict(cast(Sequence[tuple[int, datetime]], rows))
