"""Runs scans one at a time, in the order they were asked for, in one background task."""

import asyncio
from collections import deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from src.configs import handle_error

SCAN_QUEUE_TASK_NAME = "scan-queue"

type ScanJob = Callable[[], Awaitable[None]]


@dataclass(frozen=True, slots=True, kw_only=True)
class QueuedScan:
    job: ScanJob
    target_id: int | None


class ScanQueue:
    """In memory; the task ends when the queue is empty and the next submit starts a new one."""

    def __init__(self) -> None:
        # The running scan stays at the head until it ends.
        self.__scans: deque[QueuedScan] = deque()
        self.__task: asyncio.Task[None] | None = None
        self.__closed = False

    def submit(self, *, job: ScanJob, target_id: int | None = None) -> int:
        """Queue the job; the number of jobs ahead of it, the running one included."""
        # A command still running while the bot shuts down must not start a new task.
        if self.__closed:
            raise RuntimeError("the scan queue is closed")
        scans_ahead = len(self.__scans)
        self.__scans.append(QueuedScan(job=job, target_id=target_id))
        if self.__task is None:
            self.__task = asyncio.create_task(
                self.__run_until_empty(), name=SCAN_QUEUE_TASK_NAME
            )
        return scans_ahead

    def has_target(self, *, target_id: int) -> bool:
        """A scan of the target is waiting or running."""
        return any(scan.target_id == target_id for scan in self.__scans)

    async def close(self) -> None:
        """Cancel the running job, drop the waiting ones and wait for the task to end; for good."""
        self.__closed = True
        task = self.__task
        if task is None:
            return
        task.cancel()
        # wait() does not re-raise the task's cancellation but still lets ours through.
        await asyncio.wait([task])
        self.__scans.clear()
        # A task cancelled before its first step never ran its own cleanup.
        self.__task = None

    async def __run_until_empty(self) -> None:
        try:
            while self.__scans:
                try:
                    await self.__scans[0].job()
                except Exception as error:
                    handle_error(error)
                finally:
                    self.__scans.popleft()
        finally:
            self.__task = None
