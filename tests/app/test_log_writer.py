import asyncio
import logging
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Never

import pytest
from pytest_mock import MockerFixture
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from scenarios.harness.scan_workers import wait_for_scans_to_end
from src.app import LogWriter, ScanPool
from src.app.active_scan import ActiveScan
from src.db import LogRepository, Scan, StoredLogRecord
from tests.app.conftest import make_request, read_log_messages, table_rows

THIS_FILE = Path(__file__).name
SECONDS_BETWEEN_WRITES = 0.01

logger = logging.getLogger("application")


@pytest.fixture(autouse=True)
def _every_level_is_logged(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)


@pytest.fixture
def log_writer(session_factory: async_sessionmaker[AsyncSession]) -> LogWriter:
    return LogWriter(
        session_factory=session_factory,
        log_repository=LogRepository(),
        seconds_between_writes=SECONDS_BETWEEN_WRITES,
    )


def raise_value_error() -> Never:
    raise ValueError("odd page")


class TestSavedRecords:
    async def test_a_record_is_saved_as_the_console_shows_it(
        self, log_writer: LogWriter, session: AsyncSession
    ) -> None:
        handlers_before = list(logging.getLogger().handlers)
        before = datetime.now(UTC)
        async with log_writer.running():
            logger.info("Page %d read", 3)
        assert logging.getLogger().handlers == handlers_before

        [row] = await table_rows(session=session, table=StoredLogRecord.__table__)
        assert row["message"] == "Page 3 read"
        assert (row["level"], row["logger"]) == ("INFO", "application")
        assert row["location"].partition(":")[0] == THIS_FILE
        assert before <= row["created_at"] <= datetime.now(UTC)
        assert (row["traceback"], row["scan_id"]) == (None, None)

    async def test_debug_and_sqlalchemy_records_are_left_to_the_console(
        self, log_writer: LogWriter, session: AsyncSession
    ) -> None:
        async with log_writer.running():
            logger.debug("details")
            logging.getLogger("sqlalchemy.engine.Engine").warning("a write")
            logging.getLogger("sqlalchemy").warning("a pool")
            logging.getLogger("sqlalchemy_like").warning("another library")

        assert await read_log_messages(session) == ["another library"]

    async def test_the_trace_of_a_logged_exception_is_saved(
        self, log_writer: LogWriter, session: AsyncSession
    ) -> None:
        async with log_writer.running():
            try:
                raise_value_error()
            except ValueError:
                logger.exception("Library failed")

        [row] = await table_rows(session=session, table=StoredLogRecord.__table__)
        assert row["message"] == "Library failed"
        assert row["traceback"].startswith("Traceback (most recent call last):")
        assert row["traceback"].endswith("ValueError: odd page")

    async def test_what_postgresql_refuses_is_written_out(
        self, log_writer: LogWriter, session: AsyncSession
    ) -> None:
        async with log_writer.running():
            logger.info("nul \x00 and half a pair \ud83d")
            try:
                raise ValueError("nul \x00")
            except ValueError:
                logger.exception("Trace:")

        text_row, trace_row = await table_rows(
            session=session, table=StoredLogRecord.__table__
        )
        assert text_row["message"] == "nul \\x00 and half a pair \\ud83d"
        assert trace_row["traceback"].endswith("ValueError: nul \\x00")

    async def test_a_record_that_cannot_be_formatted_raises_nothing(
        self,
        log_writer: LogWriter,
        session: AsyncSession,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        # Else pytest's own handler raises.
        monkeypatch.setattr(logging, "raiseExceptions", False)

        async with log_writer.running():
            logger.info("%d pages", "three")
            logger.info("the next one")

        assert await read_log_messages(session) == ["the next one"]

    async def test_a_writer_can_run_again(
        self, log_writer: LogWriter, session: AsyncSession
    ) -> None:
        for run in ("first", "second"):
            async with log_writer.running():
                # The writer's task has begun by then.
                await asyncio.sleep(0)
                logger.info(run)

        assert await read_log_messages(session) == ["first", "second"]


class TestScanId:
    async def test_the_lines_of_a_scan_have_its_id(
        self, log_writer: LogWriter, scan_pool: ScanPool, session: AsyncSession
    ) -> None:
        async def fail(_scan: ActiveScan) -> Never:
            raise_value_error()

        async with log_writer.running():
            logger.info("before")
            for _ in range(2):
                await scan_pool.submit(make_request(work=fail))
            await wait_for_scans_to_end()
            logger.info("after")

        rows = await table_rows(session=session, table=StoredLogRecord.__table__)
        scan_ids = [
            row["id"] for row in await table_rows(session=session, table=Scan.__table__)
        ]
        assert [row["message"] for row in rows if row["scan_id"] is None] == [
            "before",
            "after",
        ]
        for scan_id in scan_ids:
            started, error, trace, finished = [
                row for row in rows if row["scan_id"] == scan_id
            ]
            assert started["message"].startswith(f"Scan started: scan_id={scan_id} ")
            assert error["message"].endswith("] ValueError: odd page")
            # Where it was raised, not where it was logged.
            raise_line = raise_value_error.__code__.co_firstlineno + 1
            assert error["location"] == f"{THIS_FILE}:{raise_line}"
            assert error["traceback"] is None
            assert trace["message"] == "Trace:"
            assert "in raise_value_error" in trace["traceback"]
            assert finished["message"].startswith(f"Scan finished: scan_id={scan_id} ")

    async def test_the_line_of_a_scan_without_a_row_is_saved(
        self, log_writer: LogWriter, scan_pool: ScanPool, session: AsyncSession
    ) -> None:
        async def find_the_target_removed(_scan: ActiveScan) -> None:
            return None

        async with log_writer.running():
            await scan_pool.submit(make_request(work=find_the_target_removed))
            await wait_for_scans_to_end()

        assert await table_rows(session=session, table=Scan.__table__) == []
        rows = await table_rows(session=session, table=StoredLogRecord.__table__)
        assert rows[-1]["message"] == f"Scan skipped: scan_id={rows[-1]['scan_id']}"


class ObservedLogRepository(LogRepository):
    """Tells the size of every batch it is given; the first can fail."""

    def __init__(self, *, fail_first_batch: bool = False) -> None:
        self.batch_sizes: asyncio.Queue[int] = asyncio.Queue()
        self.__fail_next_batch = fail_first_batch

    def add_all(
        self, *, session: AsyncSession, records: Sequence[StoredLogRecord]
    ) -> None:
        self.batch_sizes.put_nowait(len(records))
        if self.__fail_next_batch:
            self.__fail_next_batch = False
            raise OSError("database away")
        super().add_all(session=session, records=records)

    async def next_batch_sizes(self, number: int) -> list[int]:
        async with asyncio.timeout(1):
            return [await self.batch_sizes.get() for _ in range(number)]


@pytest.fixture
def stalled_commit(mocker: MockerFixture) -> asyncio.Event:
    """Commits never end; set once one has begun."""
    begun = asyncio.Event()

    async def stall(_session: AsyncSession) -> None:
        begun.set()
        await asyncio.Event().wait()

    mocker.patch.object(AsyncSession, "commit", stall)
    return begun


class TestWrites:
    async def test_records_are_written_in_batches_while_the_block_runs(
        self, session_factory: async_sessionmaker[AsyncSession]
    ) -> None:
        repository = ObservedLogRepository()
        log_writer = LogWriter(
            session_factory=session_factory,
            log_repository=repository,
            seconds_between_writes=SECONDS_BETWEEN_WRITES,
        )
        messages = [f"line {number}" for number in range(250)]

        async with log_writer.running():
            for message in messages:
                logger.info(message)
            assert await repository.next_batch_sizes(3) == [100, 100, 50]
            # Its turn comes once the last batch is committed.
            async with session_factory() as reader:
                assert await read_log_messages(reader) == messages

    async def test_a_failed_write_loses_only_its_batch_and_is_told_in_the_console_only(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        session: AsyncSession,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        log_writer = LogWriter(
            session_factory=session_factory,
            log_repository=ObservedLogRepository(fail_first_batch=True),
        )

        async with log_writer.running():
            for number in range(101):
                logger.info("line %d", number)

        assert await read_log_messages(session) == ["line 100"]
        assert "100 log records not saved: OSError: database away" in caplog.messages

    async def test_a_database_that_does_not_answer_does_not_hold_up_the_stop(
        self,
        log_writer: LogWriter,
        stalled_commit: asyncio.Event,
        monkeypatch: pytest.MonkeyPatch,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        monkeypatch.setattr("src.app.log_writer.SECONDS_FOR_LAST_WRITES", 0.01)

        async with asyncio.timeout(1), log_writer.running():
            logger.info("lost")
            await stalled_commit.wait()

        assert caplog.messages[-1] == (
            "The last log records are not saved: it took over 0.01 seconds"
        )

    async def test_a_stop_that_is_cut_off_leaves_nothing_behind(
        self, log_writer: LogWriter, stalled_commit: asyncio.Event
    ) -> None:
        handlers_before = list(logging.getLogger().handlers)

        async def log_and_stop() -> None:
            async with log_writer.running():
                logger.info("lost")

        stopping = asyncio.create_task(log_and_stop())
        await asyncio.wait_for(stalled_commit.wait(), timeout=1)
        stopping.cancel()
        await asyncio.wait({stopping})

        assert stopping.cancelled()
        assert logging.getLogger().handlers == handlers_before
        assert "log-writer" not in {task.get_name() for task in asyncio.all_tasks()}

    async def test_a_full_queue_loses_its_oldest_and_says_how_many(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        session: AsyncSession,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr("src.app.log_writer.MAX_QUEUED_RECORDS", 3)
        log_writer = LogWriter(
            session_factory=session_factory, log_repository=LogRepository()
        )

        async with log_writer.running():
            for number in range(5):
                logger.info("line %d", number)

        assert await read_log_messages(session) == [
            "line 2",
            "line 3",
            "line 4",
            "Log queue was full: 2 records only in the console",
        ]

    async def test_what_a_full_queue_lost_is_told_also_when_the_write_fails(
        self,
        session_factory: async_sessionmaker[AsyncSession],
        session: AsyncSession,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr("src.app.log_writer.MAX_QUEUED_RECORDS", 3)
        log_writer = LogWriter(
            session_factory=session_factory,
            log_repository=ObservedLogRepository(fail_first_batch=True),
        )

        async with log_writer.running():
            for number in range(5):
                logger.info("line %d", number)

        assert await read_log_messages(session) == [
            "Log queue was full: 2 records only in the console"
        ]
