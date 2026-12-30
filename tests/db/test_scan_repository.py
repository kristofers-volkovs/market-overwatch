from datetime import timedelta

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from src.db import (
    LatestScanStarts,
    ScanKind,
    ScanRepository,
    ScanStatus,
    StorageError,
)
from tests.conftest import FIXED_NOW, AddStoredError, AddStoredScan, AddStoredTarget


@pytest.fixture
def scan_repository() -> ScanRepository:
    return ScanRepository()


class TestComplete:
    async def test_sets_status_stats_and_finished_at(
        self,
        session: AsyncSession,
        scan_repository: ScanRepository,
        add_stored_target: AddStoredTarget,
        add_stored_scan: AddStoredScan,
    ) -> None:
        scan = await add_stored_scan(target=await add_stored_target())
        stats = {"new_products": 2, "errors": ["HTTP 404"]}
        finished_at = FIXED_NOW + timedelta(minutes=5)

        await scan_repository.complete(
            session=session,
            scan_id=scan.id,
            status=ScanStatus.PARTIAL,
            stats=stats,
            started_at=FIXED_NOW,
            finished_at=finished_at,
        )

        await session.refresh(scan)
        assert scan.status == ScanStatus.PARTIAL
        assert scan.stats == stats
        assert scan.finished_at == finished_at

    async def test_completing_a_finished_scan_raises(
        self,
        session: AsyncSession,
        scan_repository: ScanRepository,
        add_stored_target: AddStoredTarget,
        add_stored_scan: AddStoredScan,
    ) -> None:
        scan = await add_stored_scan(target=await add_stored_target())
        await scan_repository.complete(
            session=session,
            scan_id=scan.id,
            status=ScanStatus.FINISHED,
            stats={},
            started_at=FIXED_NOW,
            finished_at=FIXED_NOW,
        )

        with pytest.raises(StorageError):
            await scan_repository.complete(
                session=session,
                scan_id=scan.id,
                status=ScanStatus.FAILED,
                stats={"errors": 1},
                started_at=FIXED_NOW,
                finished_at=FIXED_NOW + timedelta(minutes=1),
            )

        await session.refresh(scan)
        assert scan.status == ScanStatus.FINISHED


class TestDeleteUnended:
    async def test_an_ended_scan_and_its_errors_stay(
        self,
        session: AsyncSession,
        scan_repository: ScanRepository,
        add_stored_scan: AddStoredScan,
        add_stored_error: AddStoredError,
    ) -> None:
        ended = await add_stored_scan(
            target=None, status=ScanStatus.FINISHED, finished_at=FIXED_NOW
        )
        error = await add_stored_error(scan=ended)

        await scan_repository.delete_unended(session=session, scan_id=ended.id)

        await session.refresh(error)
        assert error.scan_id == ended.id


class TestInterruptUnended:
    async def test_leaves_the_ended_scans(
        self,
        session: AsyncSession,
        scan_repository: ScanRepository,
        add_stored_scan: AddStoredScan,
    ) -> None:
        running = await add_stored_scan(target=None)
        failed = await add_stored_scan(
            target=None, status=ScanStatus.FAILED, finished_at=FIXED_NOW
        )
        now = FIXED_NOW + timedelta(days=1)

        interrupted_count = await scan_repository.interrupt_unended(
            session=session, finished_at=now
        )

        await session.refresh(running)
        await session.refresh(failed)
        assert interrupted_count == 1
        assert (running.status, running.finished_at) == (ScanStatus.INTERRUPTED, now)
        assert (failed.status, failed.finished_at) == (ScanStatus.FAILED, FIXED_NOW)


class TestLastFinishedAtByTarget:
    async def test_latest_finish_per_target(
        self,
        session: AsyncSession,
        scan_repository: ScanRepository,
        add_stored_target: AddStoredTarget,
        add_stored_scan: AddStoredScan,
    ) -> None:
        scanned = await add_stored_target()
        still_running = await add_stored_target()
        never_scanned = await add_stored_target()
        latest = FIXED_NOW + timedelta(hours=3)
        await add_stored_scan(
            target=scanned, status=ScanStatus.FINISHED, finished_at=FIXED_NOW
        )
        await add_stored_scan(
            target=scanned, status=ScanStatus.FAILED, finished_at=latest
        )
        await add_stored_scan(
            target=scanned,
            status=ScanStatus.PARTIAL,
            finished_at=FIXED_NOW + timedelta(hours=1),
        )
        await add_stored_scan(target=scanned)
        await add_stored_scan(target=still_running)
        await add_stored_scan(
            target=None, status=ScanStatus.FINISHED, finished_at=latest
        )

        last_finished = await scan_repository.last_finished_at_by_target(
            session=session,
            target_ids=[scanned.id, still_running.id, never_scanned.id],
        )

        assert last_finished == {scanned.id: latest}

    async def test_no_target_ids_gives_no_finishes(
        self, session: AsyncSession, scan_repository: ScanRepository
    ) -> None:
        last_finished = await scan_repository.last_finished_at_by_target(
            session=session, target_ids=[]
        )

        assert last_finished == {}


class TestLatestStartsByTarget:
    async def test_latest_start_of_any_kind_and_of_the_deep_ones(
        self,
        session: AsyncSession,
        scan_repository: ScanRepository,
        add_stored_target: AddStoredTarget,
        add_stored_scan: AddStoredScan,
    ) -> None:
        both_kinds = await add_stored_target()
        only_shallow = await add_stored_target()
        never_started = await add_stored_target()
        later = FIXED_NOW + timedelta(hours=1)
        await add_stored_scan(target=both_kinds)
        await add_stored_scan(
            target=both_kinds, started_at=FIXED_NOW - timedelta(days=1)
        )
        await add_stored_scan(
            target=both_kinds, kind=ScanKind.SHALLOW, started_at=later
        )
        await add_stored_scan(target=only_shallow, kind=ScanKind.SHALLOW)
        await add_stored_scan(
            target=never_started, status=ScanStatus.QUEUED, started_at=None
        )
        await add_stored_scan(target=None, started_at=later)

        latest_starts = await scan_repository.latest_starts_by_target(
            session=session,
            target_ids=[both_kinds.id, only_shallow.id, never_started.id],
        )

        assert latest_starts == {
            both_kinds.id: LatestScanStarts(any_kind=later, deep=FIXED_NOW),
            only_shallow.id: LatestScanStarts(any_kind=FIXED_NOW, deep=None),
        }

    async def test_an_interrupted_scan_does_not_count(
        self,
        session: AsyncSession,
        scan_repository: ScanRepository,
        add_stored_target: AddStoredTarget,
        add_stored_scan: AddStoredScan,
    ) -> None:
        target = await add_stored_target()
        await add_stored_scan(target=target, status=ScanStatus.FAILED)
        await add_stored_scan(
            target=target,
            status=ScanStatus.INTERRUPTED,
            started_at=FIXED_NOW + timedelta(hours=1),
        )

        latest_starts = await scan_repository.latest_starts_by_target(
            session=session, target_ids=[target.id]
        )

        assert latest_starts == {
            target.id: LatestScanStarts(any_kind=FIXED_NOW, deep=FIXED_NOW)
        }
