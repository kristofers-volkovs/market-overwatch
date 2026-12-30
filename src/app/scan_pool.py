"""Runs up to three scans at once, the others waiting in the order they were asked for."""

import asyncio
import logging
from dataclasses import dataclass

from src.app.active_scan import ActiveScan, ScanRequest, current_scan_id
from src.app.exceptions import ScanAlreadyQueuedError
from src.app.scan_recorder import ScanRecorder
from src.db import ScanStatus

logger = logging.getLogger(__name__)

MAX_RUNNING_SCANS = 3
SCAN_WORKER_TASK_NAME_PREFIX = "scan-worker-"


@dataclass(frozen=True, slots=True, kw_only=True)
class SubmittedScan:
    # Scans asked for before it, when it has to wait for some of them; 0 when it started.
    scans_ahead: int
    other_scans_running: int


class ScanPool:
    """In memory; each running scan is a worker, a task that ends with it."""

    def __init__(self, *, recorder: ScanRecorder) -> None:
        self.__recorder = recorder
        # In the order asked for, from the request until the scan has ended.
        self.__scans: list[ActiveScan] = []
        self.__workers: dict[ActiveScan, asyncio.Task[None]] = {}
        # Storing a scan takes a moment; one at a time keeps them in the order asked for.
        self.__submitting = asyncio.Lock()
        # Their scan is not in the list yet.
        self.__targets_being_queued: set[int] = set()
        self.__closed = False

    @property
    def scans(self) -> tuple[ActiveScan, ...]:
        """Every scan that has not ended, in the order asked for."""
        # One that has ended a moment ago is still listed, until its worker is replaced.
        return tuple(
            scan
            for scan in self.__scans
            if scan not in self.__workers or not self.__workers[scan].done()
        )

    def has_target(self, *, target_id: int) -> bool:
        """A scan of the target is waiting or running."""
        return target_id in self.__targets_being_queued or any(
            scan.request.target_id == target_id for scan in self.scans
        )

    async def submit(self, request: ScanRequest) -> SubmittedScan:
        """Queue the scan and start it when a worker is free.

        ScanAlreadyQueuedError when a scan of its target is waiting or running.
        """
        self.__require_open()
        target_id = request.target_id
        if target_id is None:
            return await self.__store_and_start(request)
        if self.has_target(target_id=target_id):
            logger.info("Scan refused: target %d has one already", target_id)
            raise ScanAlreadyQueuedError(
                f"target {target_id} already has a scan waiting or running"
            )
        self.__targets_being_queued.add(target_id)
        try:
            return await self.__store_and_start(request)
        finally:
            self.__targets_being_queued.remove(target_id)

    async def __store_and_start(self, request: ScanRequest) -> SubmittedScan:
        async with self.__submitting:
            # Again: it may have been closed while this waited for its turn.
            self.__require_open()
            scan = await self.__recorder.add(request)
            # Closed meanwhile: the row stays queued, and the next start marks it interrupted.
            self.__require_open()
            self.__replace_ended_workers()
            scans_before = len(self.__scans)
            running_before = len(self.__workers)
            self.__scans.append(scan)
            self.__start_waiting_scans()
        return SubmittedScan(
            scans_ahead=0 if scan in self.__workers else scans_before,
            other_scans_running=running_before,
        )

    async def close(self) -> None:
        """Cancel the running scans, drop the waiting ones and wait for the workers; for good."""
        self.__closed = True
        workers = list(self.__workers.values())
        for worker in workers:
            worker.cancel()
        if workers:
            # wait() does not re-raise a worker's cancellation but still lets ours through.
            await asyncio.wait(workers)
        self.__workers.clear()
        self.__scans.clear()

    def __require_open(self) -> None:
        # A command still running while the bot shuts down must not start a new worker.
        if self.__closed:
            raise RuntimeError("the scan pool is closed")

    def __start_waiting_scans(self) -> None:
        for scan in self.__scans:
            if len(self.__workers) == MAX_RUNNING_SCANS:
                return
            if scan in self.__workers:
                continue
            worker = asyncio.create_task(
                self.__run(scan), name=f"{SCAN_WORKER_TASK_NAME_PREFIX}{scan.scan_id}"
            )
            self.__workers[scan] = worker
            worker.add_done_callback(self.__replace_ended_workers)

    def __replace_ended_workers(self, _ended: asyncio.Task[None] | None = None) -> None:
        """At the end of every worker; earlier when a count must not include one that
        has ended a moment ago."""
        if self.__closed:
            return
        for scan, worker in list(self.__workers.items()):
            if worker.done():
                del self.__workers[scan]
                self.__scans.remove(scan)
        self.__start_waiting_scans()

    async def __run(self, scan: ActiveScan) -> None:
        # Ends with the worker, a task of its own.
        current_scan_id.set(scan.scan_id)
        await self.__recorder.start(scan)
        status: ScanStatus | None
        try:
            status = await scan.request.work(scan)
        except Exception as error:
            await self.__recorder.save_error(scan=scan, error=error)
            status = ScanStatus.FAILED
        await self.__recorder.end(scan=scan, status=status)
