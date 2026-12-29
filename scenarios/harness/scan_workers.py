"""Finding the scans the application runs, and waiting for them to end."""

import asyncio

from src.app import SCAN_WORKER_TASK_NAME_PREFIX

SCANS_END_TIMEOUT_SECONDS = 5.0


def scan_workers() -> list[asyncio.Task[object]]:
    return [
        task
        for task in asyncio.all_tasks()
        if task.get_name().startswith(SCAN_WORKER_TASK_NAME_PREFIX)
    ]


async def wait_for_scans_to_end() -> None:
    """Until none runs or waits; raises what a worker raises meanwhile, or TimeoutError."""
    async with asyncio.timeout(SCANS_END_TIMEOUT_SECONDS):
        while True:
            if workers := scan_workers():
                await asyncio.gather(*workers)
                continue
            # A worker can have ended just now, and not be listed any more, while the
            # scan it makes room for starts only in the loop's next round.
            await asyncio.sleep(0)
            if not scan_workers():
                return
