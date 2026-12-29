import asyncio
from collections import defaultdict
from collections.abc import AsyncIterator
from unittest.mock import AsyncMock

import pytest

from scenarios.harness.scan_workers import scan_workers, wait_for_scans_to_end
from src.app import (
    MAX_RUNNING_SCANS,
    ScanAlreadyQueuedError,
    ScanPool,
    ScanStatus,
)
from src.app.active_scan import ActiveScan, ScanRequest, ScanWork
from src.app.scan_pool import SubmittedScan
from tests.app.conftest import make_request

TIMEOUT_SECONDS = 1


class HeldScans:
    """Scans by name that run until released."""

    def __init__(self) -> None:
        self.started: list[str] = []
        self.ended: list[str] = []
        self.__releases: defaultdict[str, asyncio.Event] = defaultdict(asyncio.Event)
        self.__start_seen = asyncio.Condition()

    def work(self, name: str) -> ScanWork:
        async def scan_until_released(_scan: ActiveScan) -> ScanStatus:
            async with self.__start_seen:
                self.started.append(name)
                self.__start_seen.notify_all()
            await self.__releases[name].wait()
            self.ended.append(name)
            return ScanStatus.FINISHED

        return scan_until_released

    def release(self, *names: str) -> None:
        for name in names:
            self.__releases[name].set()

    async def wait_for_starts(self, number: int) -> None:
        async with asyncio.timeout(TIMEOUT_SECONDS), self.__start_seen:
            await self.__start_seen.wait_for(lambda: len(self.started) >= number)


@pytest.fixture
def held_scans() -> HeldScans:
    return HeldScans()


@pytest.fixture
def scan_recorder(scan_recorder_mock: AsyncMock) -> AsyncMock:
    return scan_recorder_mock


@pytest.fixture
async def scan_pool(scan_recorder: AsyncMock) -> AsyncIterator[ScanPool]:
    """Without a database, which only the recorder uses."""
    pool = ScanPool(recorder=scan_recorder)
    yield pool
    await pool.close()


class TestScanPool:
    async def test_three_run_at_once_and_the_next_starts_when_one_ends(
        self, scan_pool: ScanPool, held_scans: HeldScans
    ) -> None:
        names = ["a", "b", "c", "d", "e"]
        for name in names:
            await scan_pool.submit(make_request(work=held_scans.work(name)))
        await held_scans.wait_for_starts(MAX_RUNNING_SCANS)
        await asyncio.sleep(0)

        assert held_scans.started == ["a", "b", "c"]
        held_scans.release("b")
        await held_scans.wait_for_starts(MAX_RUNNING_SCANS + 1)
        assert held_scans.started == ["a", "b", "c", "d"]
        held_scans.release(*names)
        await wait_for_scans_to_end()
        assert sorted(held_scans.ended) == names
        assert scan_pool.scans == ()

    async def test_submit_tells_how_many_are_before_a_scan_that_has_to_wait(
        self, scan_pool: ScanPool, held_scans: HeldScans
    ) -> None:
        names = ["a", "b", "c", "d", "e"]

        submitted = [
            await scan_pool.submit(make_request(work=held_scans.work(name)))
            for name in names
        ]

        assert [each.scans_ahead for each in submitted] == [0, 0, 0, 3, 4]
        assert [each.other_scans_running for each in submitted] == [0, 1, 2, 3, 3]
        held_scans.release(*names)
        await wait_for_scans_to_end()

    async def test_a_target_has_one_scan_at_a_time(
        self, scan_pool: ScanPool, scan_recorder: AsyncMock, held_scans: HeldScans
    ) -> None:
        await scan_pool.submit(make_request(target_id=1, work=held_scans.work("a")))

        assert scan_pool.has_target(target_id=1)
        assert not scan_pool.has_target(target_id=2)
        with pytest.raises(ScanAlreadyQueuedError):
            await scan_pool.submit(make_request(target_id=1))
        assert scan_recorder.add.await_count == 1

        held_scans.release("a")
        await wait_for_scans_to_end()
        assert not scan_pool.has_target(target_id=1)
        await scan_pool.submit(make_request(target_id=1))
        await wait_for_scans_to_end()

    async def test_scans_asked_for_at_once_keep_their_order(
        self, scan_pool: ScanPool, scan_recorder: AsyncMock, held_scans: HeldScans
    ) -> None:
        add = scan_recorder.add.side_effect
        first_may_be_stored = asyncio.Event()

        async def store_first_slowly(request: ScanRequest) -> ActiveScan:
            if request.target_id == 1:
                await first_may_be_stored.wait()
            scan: ActiveScan = await add(request)
            return scan

        scan_recorder.add.side_effect = store_first_slowly
        submissions = [
            asyncio.create_task(
                scan_pool.submit(
                    make_request(target_id=target_id, work=held_scans.work("any"))
                )
            )
            for target_id in (1, 2, 1)
        ]
        await asyncio.sleep(0)
        first_may_be_stored.set()

        first, second, repeated = await asyncio.gather(
            *submissions, return_exceptions=True
        )

        assert first == SubmittedScan(scans_ahead=0, other_scans_running=0)
        assert second == SubmittedScan(scans_ahead=0, other_scans_running=1)
        assert isinstance(repeated, ScanAlreadyQueuedError)
        assert [scan.request.target_id for scan in scan_pool.scans] == [1, 2]
        held_scans.release("any")
        await wait_for_scans_to_end()

    async def test_a_scan_that_could_not_be_stored_leaves_its_target_free(
        self, scan_pool: ScanPool, scan_recorder: AsyncMock
    ) -> None:
        scan_recorder.add.side_effect = OSError("database down")

        with pytest.raises(OSError, match="database down"):
            await scan_pool.submit(make_request(target_id=1))

        assert not scan_pool.has_target(target_id=1)
        assert scan_pool.scans == ()

    async def test_a_scan_that_raises_fails_and_the_others_go_on(
        self, scan_pool: ScanPool, scan_recorder: AsyncMock, held_scans: HeldScans
    ) -> None:
        error = RuntimeError("broke")

        async def broken_scan(_scan: ActiveScan) -> ScanStatus:
            raise error

        await scan_pool.submit(make_request(work=held_scans.work("a")))
        await scan_pool.submit(make_request(target_id=1, work=broken_scan))
        [running, broken] = scan_pool.scans
        await held_scans.wait_for_starts(1)
        held_scans.release("a")
        await wait_for_scans_to_end()

        scan_recorder.save_error.assert_awaited_once_with(scan=broken, error=error)
        scan_recorder.end.assert_any_await(scan=broken, status=ScanStatus.FAILED)
        scan_recorder.end.assert_any_await(scan=running, status=ScanStatus.FINISHED)

    async def test_close_cancels_the_running_and_drops_the_waiting(
        self, scan_pool: ScanPool, scan_recorder: AsyncMock, held_scans: HeldScans
    ) -> None:
        for name in ("a", "b", "c", "d"):
            await scan_pool.submit(make_request(work=held_scans.work(name)))
        await held_scans.wait_for_starts(MAX_RUNNING_SCANS)

        await asyncio.wait_for(scan_pool.close(), timeout=TIMEOUT_SECONDS)
        await asyncio.sleep(0)

        assert held_scans.started == ["a", "b", "c"]
        assert held_scans.ended == []
        assert scan_pool.scans == ()
        assert scan_workers() == []
        # Their rows say interrupted at the next start.
        scan_recorder.end.assert_not_awaited()
        await asyncio.wait_for(scan_pool.close(), timeout=TIMEOUT_SECONDS)

    async def test_nothing_starts_after_close(
        self, scan_pool: ScanPool, scan_recorder: AsyncMock
    ) -> None:
        add = scan_recorder.add.side_effect

        async def close_meanwhile(request: ScanRequest) -> ActiveScan:
            await scan_pool.close()
            scan: ActiveScan = await add(request)
            return scan

        scan_recorder.add.side_effect = close_meanwhile
        with pytest.raises(RuntimeError, match="closed"):
            await scan_pool.submit(make_request())
        with pytest.raises(RuntimeError, match="closed"):
            await scan_pool.submit(make_request())

        assert scan_recorder.add.await_count == 1
        assert scan_workers() == []

    async def test_close_right_after_submit_runs_nothing(
        self, scan_pool: ScanPool, held_scans: HeldScans
    ) -> None:
        await scan_pool.submit(make_request(work=held_scans.work("a")))

        await asyncio.wait_for(scan_pool.close(), timeout=TIMEOUT_SECONDS)

        assert held_scans.started == []
        assert scan_workers() == []
