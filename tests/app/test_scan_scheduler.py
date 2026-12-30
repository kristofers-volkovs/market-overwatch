import asyncio
from collections.abc import AsyncGenerator
from contextlib import AsyncExitStack, asynccontextmanager
from datetime import datetime, timedelta
from typing import cast
from unittest.mock import AsyncMock

import pytest
from pytest_mock import MockerFixture
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.app import (
    ErrorService,
    ScanAlreadyQueuedError,
    ScanPool,
    ScanScheduler,
    SettingKey,
    SettingsService,
)
from src.app.active_scan import ScanRequest
from src.db import (
    OverwatchTarget,
    OverwatchTargetRepository,
    ScanKind,
    ScanRepository,
    ScanStatus,
    StoredError,
)
from tests.app.conftest import table_rows
from tests.conftest import FIXED_NOW, AddStoredScan, AddStoredTarget


class WallClock:
    def __init__(self) -> None:
        self.now = FIXED_NOW

    def __call__(self) -> datetime:
        return self.now


@pytest.fixture
def wall_clock() -> WallClock:
    return WallClock()


@pytest.fixture
def scan_pool_mock(mocker: MockerFixture) -> AsyncMock:
    """Takes every scan and runs none; no target is busy."""
    mock: AsyncMock = mocker.AsyncMock(spec=ScanPool)
    mock.has_target.return_value = False
    return mock


@pytest.fixture
def scan_scheduler(
    session_factory: async_sessionmaker[AsyncSession],
    settings_service: SettingsService,
    scan_pool_mock: AsyncMock,
    target_scan_service_mock: AsyncMock,
    error_service: ErrorService,
    wall_clock: WallClock,
) -> ScanScheduler:
    return ScanScheduler(
        session_factory=session_factory,
        settings_service=settings_service,
        scan_pool=scan_pool_mock,
        target_scan_service=target_scan_service_mock,
        target_repository=OverwatchTargetRepository(),
        scan_repository=ScanRepository(),
        error_service=error_service,
        seconds_between_wakes=0,
        now=wall_clock,
    )


def queued_scans(scan_pool_mock: AsyncMock) -> list[tuple[int | None, ScanKind, int]]:
    """Target id, kind and page limit of every scan asked for."""
    requests = [
        cast(ScanRequest, call.args[0])
        for call in scan_pool_mock.submit.await_args_list
    ]
    return [
        (request.target_id, request.kind, request.page_limit) for request in requests
    ]


@asynccontextmanager
async def running_until_idle(
    *,
    scan_scheduler: ScanScheduler,
    session_factory: async_sessionmaker[AsyncSession],
) -> AsyncGenerator[None]:
    """`running`, stopped in a turn of its own: a query cancelled halfway would break
    the shared connection."""
    async with AsyncExitStack() as stack:
        await stack.enter_async_context(scan_scheduler.running())
        yield
        async with session_factory():
            await stack.aclose()


async def add_unreadable_target(
    *, session: AsyncSession, add_stored_target: AddStoredTarget
) -> OverwatchTarget:
    """One whose stored filters no longer fit the code."""
    target = await add_stored_target()
    target.filters = [{"unknown": "shape"}]
    await session.flush()
    return target


class TestQueueDueScans:
    async def test_each_target_gets_the_scan_it_is_due_for(
        self,
        scan_scheduler: ScanScheduler,
        scan_pool_mock: AsyncMock,
        add_stored_target: AddStoredTarget,
        add_stored_scan: AddStoredScan,
    ) -> None:
        new = await add_stored_target()
        shallow_due = await add_stored_target()
        deep_due = await add_stored_target()
        not_due = await add_stored_target()
        await add_stored_target(is_deleted=True)
        for target, hours in ((shallow_due, 1), (deep_due, 24), (not_due, 0)):
            await add_stored_scan(
                target=target,
                status=ScanStatus.FINISHED,
                started_at=FIXED_NOW - timedelta(hours=hours),
            )

        await scan_scheduler.queue_due_scans()

        assert queued_scans(scan_pool_mock) == [
            (new.id, ScanKind.DEEP, 20),
            (shallow_due.id, ScanKind.SHALLOW, 1),
            (deep_due.id, ScanKind.DEEP, 20),
        ]

    async def test_a_changed_interval_counts_from_the_next_wake(
        self,
        scan_scheduler: ScanScheduler,
        scan_pool_mock: AsyncMock,
        settings_service: SettingsService,
        add_stored_target: AddStoredTarget,
        add_stored_scan: AddStoredScan,
    ) -> None:
        target = await add_stored_target()
        await add_stored_scan(
            target=target, started_at=FIXED_NOW - timedelta(minutes=30)
        )
        await scan_scheduler.queue_due_scans()
        assert queued_scans(scan_pool_mock) == []

        await settings_service.edit(key=SettingKey.SHALLOW_SCAN_INTERVAL, text="20m")
        await scan_scheduler.queue_due_scans()

        assert queued_scans(scan_pool_mock) == [(target.id, ScanKind.SHALLOW, 1)]

    async def test_a_busy_target_is_left_alone(
        self,
        scan_scheduler: ScanScheduler,
        scan_pool_mock: AsyncMock,
        add_stored_target: AddStoredTarget,
    ) -> None:
        busy = await add_stored_target()
        idle = await add_stored_target()
        scan_pool_mock.has_target.side_effect = lambda *, target_id: (
            target_id == busy.id
        )

        await scan_scheduler.queue_due_scans()

        assert queued_scans(scan_pool_mock) == [(idle.id, ScanKind.DEEP, 20)]

    async def test_a_scan_the_owner_asked_for_meanwhile_is_no_error(
        self,
        scan_scheduler: ScanScheduler,
        scan_pool_mock: AsyncMock,
        session: AsyncSession,
        add_stored_target: AddStoredTarget,
    ) -> None:
        await add_stored_target()
        await add_stored_target()
        scan_pool_mock.submit.side_effect = ScanAlreadyQueuedError("has one")

        await scan_scheduler.queue_due_scans()
        await scan_scheduler.queue_due_scans()

        # No failure either: both are asked for again at the next wake.
        assert scan_pool_mock.submit.await_count == 4
        assert await table_rows(session=session, table=StoredError.__table__) == []

    async def test_a_target_that_cannot_be_queued_is_tried_again_after_an_interval(
        self,
        scan_scheduler: ScanScheduler,
        scan_pool_mock: AsyncMock,
        wall_clock: WallClock,
        session: AsyncSession,
        add_stored_target: AddStoredTarget,
    ) -> None:
        unreadable = await add_unreadable_target(
            session=session, add_stored_target=add_stored_target
        )
        other = await add_stored_target()

        await scan_scheduler.queue_due_scans()
        wall_clock.now += timedelta(minutes=59)
        await scan_scheduler.queue_due_scans()

        assert queued_scans(scan_pool_mock) == [(other.id, ScanKind.DEEP, 20)] * 2
        [error] = await table_rows(session=session, table=StoredError.__table__)
        assert error["error_type"] == "ValidationError"
        assert f"target_id={unreadable.id}" in error["stack_trace"]
        wall_clock.now += timedelta(minutes=1)
        await scan_scheduler.queue_due_scans()
        assert len(await table_rows(session=session, table=StoredError.__table__)) == 2

    async def test_the_wait_counts_from_the_failure_itself(
        self,
        scan_scheduler: ScanScheduler,
        scan_pool_mock: AsyncMock,
        wall_clock: WallClock,
        add_stored_target: AddStoredTarget,
    ) -> None:
        await add_stored_target()

        def fail_slowly(_request: ScanRequest) -> None:
            wall_clock.now += timedelta(minutes=45)
            raise OSError("database away")

        scan_pool_mock.submit.side_effect = fail_slowly
        await scan_scheduler.queue_due_scans()
        wall_clock.now += timedelta(minutes=30)
        await scan_scheduler.queue_due_scans()

        assert scan_pool_mock.submit.await_count == 1

    async def test_a_failure_before_a_queued_scan_holds_nothing_up(
        self,
        scan_scheduler: ScanScheduler,
        scan_pool_mock: AsyncMock,
        settings_service: SettingsService,
        wall_clock: WallClock,
        add_stored_target: AddStoredTarget,
        add_stored_scan: AddStoredScan,
    ) -> None:
        target = await add_stored_target()
        await add_stored_scan(target=target, started_at=FIXED_NOW - timedelta(hours=22))
        scan_pool_mock.submit.side_effect = [OSError("database away"), None, None]
        await scan_scheduler.queue_due_scans()
        wall_clock.now += timedelta(hours=1)
        await scan_scheduler.queue_due_scans()
        await add_stored_scan(
            target=target, kind=ScanKind.SHALLOW, started_at=wall_clock.now
        )
        # The failure would count again: it is only two hours old when deep is due.
        await settings_service.edit(key=SettingKey.SHALLOW_SCAN_INTERVAL, text="4h")
        wall_clock.now += timedelta(hours=1)

        await scan_scheduler.queue_due_scans()

        assert [kind for _, kind, _ in queued_scans(scan_pool_mock)] == [
            ScanKind.SHALLOW,
            ScanKind.SHALLOW,
            ScanKind.DEEP,
        ]


class TestRunning:
    async def test_a_wake_that_fails_is_saved_and_the_next_one_comes(
        self,
        scan_scheduler: ScanScheduler,
        scan_pool_mock: AsyncMock,
        session_factory: async_sessionmaker[AsyncSession],
        session: AsyncSession,
        add_stored_target: AddStoredTarget,
    ) -> None:
        await add_stored_target()
        second_wake = asyncio.Event()

        def fail_once(**_: int) -> bool:
            if scan_pool_mock.has_target.call_count == 1:
                raise RuntimeError("broken wake")
            second_wake.set()
            return True

        scan_pool_mock.has_target.side_effect = fail_once

        async with running_until_idle(
            scan_scheduler=scan_scheduler, session_factory=session_factory
        ):
            await asyncio.wait_for(second_wake.wait(), timeout=1)

        [error] = await table_rows(session=session, table=StoredError.__table__)
        assert error["message"] == "broken wake"

    async def test_nothing_is_queued_after_the_block(
        self,
        scan_scheduler: ScanScheduler,
        scan_pool_mock: AsyncMock,
        session_factory: async_sessionmaker[AsyncSession],
        add_stored_target: AddStoredTarget,
    ) -> None:
        await add_stored_target()
        first_scan = asyncio.Event()
        scan_pool_mock.submit.side_effect = lambda _request: first_scan.set()

        async with running_until_idle(
            scan_scheduler=scan_scheduler, session_factory=session_factory
        ):
            await asyncio.wait_for(first_scan.wait(), timeout=1)

        assert "queueing the due scans" not in {
            task.get_name() for task in asyncio.all_tasks()
        }
