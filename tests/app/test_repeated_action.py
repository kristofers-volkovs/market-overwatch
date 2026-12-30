import asyncio

from pytest_mock import MockerFixture
from sqlalchemy.ext.asyncio import AsyncSession

from src.app import ErrorService
from src.app.repeated_action import repeated_action
from src.db import StoredError
from tests.app.conftest import table_rows


async def test_an_error_is_saved_and_the_next_time_comes(
    error_service: ErrorService, session: AsyncSession
) -> None:
    is_first_time = True
    second_time = asyncio.Event()

    async def fail_once() -> None:
        nonlocal is_first_time
        if is_first_time:
            is_first_time = False
            raise RuntimeError("broken")
        second_time.set()
        await asyncio.Event().wait()

    async with repeated_action(
        action=fail_once,
        description="failing once",
        seconds_between=0,
        error_service=error_service,
    ):
        await asyncio.wait_for(second_time.wait(), timeout=1)

    [error] = await table_rows(session=session, table=StoredError.__table__)
    assert error["message"] == "broken"
    assert "while failing once" in error["stack_trace"]
    assert "failing once" not in {task.get_name() for task in asyncio.all_tasks()}


async def test_it_waits_between_two_times(
    error_service: ErrorService, mocker: MockerFixture
) -> None:
    action = mocker.AsyncMock()

    async with repeated_action(
        action=action,
        description="acting",
        seconds_between=3600,
        error_service=error_service,
    ):
        for _ in range(5):
            await asyncio.sleep(0)

    assert action.await_count == 1
