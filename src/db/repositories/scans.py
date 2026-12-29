"""Scans of targets."""

from collections.abc import Sequence
from datetime import datetime
from typing import Any, cast

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.exceptions import StorageError
from src.db.models import UNENDED_STATUSES, Scan, ScanStatus, StoredError
from src.db.repositories.base import BaseRepository


class ScanRepository(BaseRepository[Scan]):
    _model = Scan

    async def write_progress(
        self,
        *,
        session: AsyncSession,
        scan_id: int,
        started_at: datetime,
        stats: dict[str, Any],
    ) -> None:
        """The scan is running, and this far."""
        await self.__change_unended(
            session=session,
            scan_id=scan_id,
            values={
                "status": ScanStatus.RUNNING,
                "started_at": started_at,
                "stats": stats,
            },
        )

    async def complete(
        self,
        *,
        session: AsyncSession,
        scan_id: int,
        status: ScanStatus,
        stats: dict[str, Any],
        started_at: datetime,
        finished_at: datetime,
    ) -> None:
        await self.__change_unended(
            session=session,
            scan_id=scan_id,
            values={
                "status": status,
                "stats": stats,
                "started_at": started_at,
                "finished_at": finished_at,
            },
        )

    async def delete_unended(self, *, session: AsyncSession, scan_id: int) -> None:
        """Forget a scan that did nothing; an error it met all the same stays without it."""
        unended_scan_conditions = (
            Scan.id == scan_id,
            Scan.status.in_(UNENDED_STATUSES),
        )
        await session.execute(
            update(StoredError)
            .where(
                StoredError.scan_id.in_(select(Scan.id).where(*unended_scan_conditions))
            )
            .values(scan_id=None)
        )
        await session.execute(delete(Scan).where(*unended_scan_conditions))

    async def interrupt_unended(
        self, *, session: AsyncSession, finished_at: datetime
    ) -> int:
        """Mark every scan that never ended interrupted; how many there were.

        Their errors are counted anew: one may be saved after the last progress was.
        """
        error_count = (
            select(func.count()).where(StoredError.scan_id == Scan.id).scalar_subquery()
        )
        statement = (
            update(Scan)
            .where(Scan.status.in_(UNENDED_STATUSES))
            .values(
                status=ScanStatus.INTERRUPTED,
                finished_at=finished_at,
                stats=Scan.stats.concat(
                    func.jsonb_build_object("error_count", error_count)
                ),
            )
            .returning(Scan.id)
        )
        return len((await session.scalars(statement)).all())

    async def count_ended(self, *, session: AsyncSession) -> int:
        statement = select(func.count()).where(Scan.finished_at.is_not(None))
        return (await session.scalars(statement)).one()

    async def list_ended(
        self, *, session: AsyncSession, offset: int, limit: int
    ) -> list[Scan]:
        """Newest end first."""
        statement = (
            select(Scan)
            .where(Scan.finished_at.is_not(None))
            .order_by(Scan.finished_at.desc(), Scan.id.desc())
            .offset(offset)
            .limit(limit)
        )
        return list((await session.scalars(statement)).all())

    async def last_finished_at_by_target(
        self, *, session: AsyncSession, target_ids: Sequence[int]
    ) -> dict[int, datetime]:
        """Latest end over each target's scans, interrupted ones left out; without one the target is absent."""
        statement = (
            select(Scan.target_id, func.max(Scan.finished_at))
            .where(
                Scan.target_id.in_(target_ids),
                Scan.finished_at.is_not(None),
                Scan.status != ScanStatus.INTERRUPTED,
            )
            .group_by(Scan.target_id)
        )
        rows = (await session.execute(statement)).all()
        # The filters leave no scan without a target and no group without a finish.
        return dict(cast(Sequence[tuple[int, datetime]], rows))

    async def __change_unended(
        self, *, session: AsyncSession, scan_id: int, values: dict[str, Any]
    ) -> None:
        statement = (
            update(Scan)
            .where(Scan.id == scan_id, Scan.status.in_(UNENDED_STATUSES))
            .values(values)
            .returning(Scan.id)
        )
        if await session.scalar(statement) is None:
            raise StorageError(f"Scan {scan_id} is gone or has ended")
