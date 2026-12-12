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
        self.__waiting: deque[QueuedScan] = deque()
        self.__running: QueuedScan | None = None
        self.__task: asyncio.Task[None] | None = None

    def submit(self, *, job: ScanJob, target_id: int | None = None) -> int:
        """Queue the job; the number of jobs ahead of it, the running one included."""
        scans_ahead = len(self.__waiting) + (1 if self.__running is not None else 0)
        self.__waiting.append(QueuedScan(job=job, target_id=target_id))
        if self.__task is None:
            self.__task = asyncio.create_task(
                self.__run_until_empty(), name=SCAN_QUEUE_TASK_NAME
            )
        return scans_ahead

    def has_target(self, *, target_id: int) -> bool:
        """A scan of the target is waiting or running."""
        queued = [*self.__waiting, self.__running]
        return any(scan is not None and scan.target_id == target_id for scan in queued)

    async def close(self) -> None:
        """Cancel the running job, drop the waiting ones and wait for the task to end."""
        self.__waiting.clear()
        task = self.__task
        if task is None:
            return
        task.cancel()
        # wait() does not re-raise the task's cancellation but still lets ours through.
        await asyncio.wait([task])
        # A task cancelled before its first step never ran its own cleanup.
        self.__running = None
        self.__task = None

    async def __run_until_empty(self) -> None:
        try:
            while self.__waiting:
                self.__running = self.__waiting.popleft()
                try:
                    await self.__running.job()
                except Exception as exc:
                    handle_error(exc)
                finally:
                    self.__running = None
        finally:
            self.__task = None
