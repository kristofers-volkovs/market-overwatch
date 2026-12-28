import asyncio
import logging

import pytest

from src.app import ScanQueue
from src.app.scan_queue import ScanJob
from tests.app.conftest import queue_tasks, wait_for_queue_to_end

TIMEOUT_SECONDS = 1


def recording_job(*, name: str, events: list[str]) -> ScanJob:
    async def job() -> None:
        events.append(name)

    return job


def blocked_job(
    *, name: str, events: list[str], started: asyncio.Event, release: asyncio.Event
) -> ScanJob:
    async def job() -> None:
        events.append(f"{name} started")
        started.set()
        await release.wait()
        events.append(f"{name} ended")

    return job


class TestScanQueue:
    async def test_runs_jobs_one_at_a_time_in_submit_order(
        self, scan_queue: ScanQueue
    ) -> None:
        events: list[str] = []
        started = asyncio.Event()
        release = asyncio.Event()

        scan_queue.submit(
            job=blocked_job(
                name="first", events=events, started=started, release=release
            )
        )
        scan_queue.submit(job=recording_job(name="second", events=events))
        await asyncio.wait_for(started.wait(), timeout=TIMEOUT_SECONDS)
        await asyncio.sleep(0)

        assert events == ["first started"]
        release.set()
        await wait_for_queue_to_end()
        assert events == ["first started", "first ended", "second"]

    async def test_submit_returns_the_number_of_jobs_ahead(
        self, scan_queue: ScanQueue
    ) -> None:
        events: list[str] = []
        started = asyncio.Event()
        release = asyncio.Event()

        scans_ahead = [
            scan_queue.submit(
                job=blocked_job(
                    name="first", events=events, started=started, release=release
                )
            ),
            scan_queue.submit(job=recording_job(name="second", events=events)),
        ]
        await asyncio.wait_for(started.wait(), timeout=TIMEOUT_SECONDS)
        scans_ahead.append(
            scan_queue.submit(job=recording_job(name="third", events=events))
        )

        assert scans_ahead == [0, 1, 2]
        release.set()
        await wait_for_queue_to_end()

    async def test_has_target_while_waiting_and_running(
        self, scan_queue: ScanQueue
    ) -> None:
        events: list[str] = []
        first_started = asyncio.Event()
        first_release = asyncio.Event()
        second_started = asyncio.Event()
        second_release = asyncio.Event()

        scan_queue.submit(
            job=blocked_job(
                name="first",
                events=events,
                started=first_started,
                release=first_release,
            ),
            target_id=1,
        )
        scan_queue.submit(
            job=blocked_job(
                name="second",
                events=events,
                started=second_started,
                release=second_release,
            ),
            target_id=2,
        )
        scan_queue.submit(job=recording_job(name="third", events=events))
        await asyncio.wait_for(first_started.wait(), timeout=TIMEOUT_SECONDS)

        assert scan_queue.has_target(target_id=1)
        assert scan_queue.has_target(target_id=2)
        assert not scan_queue.has_target(target_id=3)

        first_release.set()
        await asyncio.wait_for(second_started.wait(), timeout=TIMEOUT_SECONDS)
        assert not scan_queue.has_target(target_id=1)
        assert scan_queue.has_target(target_id=2)

        second_release.set()
        await wait_for_queue_to_end()
        assert not scan_queue.has_target(target_id=2)
        assert events[-1] == "third"

    async def test_a_job_that_raises_is_logged_and_the_next_runs(
        self, scan_queue: ScanQueue, caplog: pytest.LogCaptureFixture
    ) -> None:
        events: list[str] = []

        async def broken_job() -> None:
            raise RuntimeError("job broke")

        scan_queue.submit(job=broken_job, target_id=1)
        scan_queue.submit(job=recording_job(name="second", events=events))
        await wait_for_queue_to_end()

        assert events == ["second"]
        assert not scan_queue.has_target(target_id=1)
        error_lines = [
            record.getMessage()
            for record in caplog.records
            if record.levelno == logging.ERROR and record.getMessage() != "Trace:"
        ]
        assert error_lines == ["RuntimeError: job broke"]

    async def test_close_cancels_the_running_job_and_drops_the_waiting(
        self, scan_queue: ScanQueue
    ) -> None:
        events: list[str] = []
        started = asyncio.Event()
        never_released = asyncio.Event()

        scan_queue.submit(
            job=blocked_job(
                name="first",
                events=events,
                started=started,
                release=never_released,
            ),
            target_id=1,
        )
        scan_queue.submit(job=recording_job(name="second", events=events), target_id=2)
        await asyncio.wait_for(started.wait(), timeout=TIMEOUT_SECONDS)

        await asyncio.wait_for(scan_queue.close(), timeout=TIMEOUT_SECONDS)
        await asyncio.sleep(0)

        assert events == ["first started"]
        assert not scan_queue.has_target(target_id=1)
        assert not scan_queue.has_target(target_id=2)
        assert queue_tasks() == []
        await asyncio.wait_for(scan_queue.close(), timeout=TIMEOUT_SECONDS)

    async def test_a_submit_during_or_after_close_is_refused(
        self, scan_queue: ScanQueue
    ) -> None:
        started = asyncio.Event()
        refusals: list[RuntimeError] = []

        async def submit_when_cancelled() -> None:
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                # An assertion here would be lost: nobody awaits the job's outcome.
                try:
                    scan_queue.submit(job=recording_job(name="late", events=[]))
                except RuntimeError as refusal:
                    refusals.append(refusal)

        scan_queue.submit(job=submit_when_cancelled)
        await asyncio.wait_for(started.wait(), timeout=TIMEOUT_SECONDS)
        await asyncio.wait_for(scan_queue.close(), timeout=TIMEOUT_SECONDS)

        assert [str(refusal) for refusal in refusals] == ["the scan queue is closed"]
        with pytest.raises(RuntimeError, match="closed"):
            scan_queue.submit(job=recording_job(name="later", events=[]))
        assert queue_tasks() == []

    async def test_close_when_idle_returns(self, scan_queue: ScanQueue) -> None:
        await asyncio.wait_for(scan_queue.close(), timeout=TIMEOUT_SECONDS)
        await asyncio.wait_for(scan_queue.close(), timeout=TIMEOUT_SECONDS)

    async def test_a_job_after_the_queue_went_idle_runs_with_none_ahead(
        self, scan_queue: ScanQueue
    ) -> None:
        events: list[str] = []

        scan_queue.submit(job=recording_job(name="first", events=events))
        await wait_for_queue_to_end()
        scans_ahead = scan_queue.submit(job=recording_job(name="second", events=events))
        await wait_for_queue_to_end()

        assert scans_ahead == 0
        assert events == ["first", "second"]

    async def test_close_right_after_submit_runs_nothing(
        self, scan_queue: ScanQueue
    ) -> None:
        events: list[str] = []

        scan_queue.submit(job=recording_job(name="first", events=events), target_id=1)
        await asyncio.wait_for(scan_queue.close(), timeout=TIMEOUT_SECONDS)
        await asyncio.sleep(0)

        assert events == []
        assert not scan_queue.has_target(target_id=1)
        assert queue_tasks() == []
