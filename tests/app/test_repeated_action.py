import asyncio

from sqlalchemy.ext.asyncio import AsyncSession

from src.app import ErrorService
from src.app.repeated_action import repeated_action
from src.db import StoredError
from tests.app.conftest import table_rows


async def test_an_error_is_saved_and_the_next_time_comes(
    error_service: ErrorService, session: AsyncSession
) -> None:
    calls: list[int] = []
    second_call = asyncio.Event()

    async def fail_once() -> None:
        calls.append(len(calls))
        if len(calls) == 1:
            raise RuntimeError("broken")
        second_call.set()
        await asyncio.Event().wait()

    async with repeated_action(
        action=fail_once,
        description="counting",
        seconds_between=0,
        error_service=error_service,
    ):
        await asyncio.wait_for(second_call.wait(), timeout=1)

    [error] = await table_rows(session=session, table=StoredError.__table__)
    assert error["message"] == "broken"
    assert "while counting" in error["stack_trace"]
    assert "counting" not in {task.get_name() for task in asyncio.all_tasks()}


async def test_it_waits_between_two_times(error_service: ErrorService) -> None:
    calls: list[int] = []

    async def count() -> None:
        calls.append(len(calls))

    async with repeated_action(
        action=count,
        description="counting",
        seconds_between=3600,
        error_service=error_service,
    ):
        for _ in range(5):
            await asyncio.sleep(0)

    assert calls == [0]
