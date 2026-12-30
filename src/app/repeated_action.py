"""Background work that is done again and again while the application runs."""

import asyncio
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager

from src.app.error_service import ErrorService
from src.configs import error_context


@asynccontextmanager
async def repeated_action(
    *,
    action: Callable[[], Awaitable[None]],
    description: str,
    seconds_between: float,
    error_service: ErrorService,
) -> AsyncGenerator[None]:
    """Do it at once and then after every pause, until the block ends.

    An error is saved, and the next time comes all the same.
    """

    async def repeat() -> None:
        while True:
            try:
                with error_context(description):
                    await action()
            except Exception as error:
                await error_service.save(error=error)
            await asyncio.sleep(seconds_between)

    task = asyncio.create_task(repeat(), name=description)
    try:
        yield
    finally:
        task.cancel()
        await asyncio.wait({task})
