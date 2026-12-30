"""Saves the application's log in the database, without slowing down who logs."""

import asyncio
import logging
from collections import deque
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager, suppress
from datetime import UTC, datetime

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.app.active_scan import current_scan_id
from src.app.storable_text import storable_text
from src.configs import collect_chain, describe_exception
from src.db import StoredLogRecord
from src.db.repositories.protocols import LogRepositoryProtocol

logger = logging.getLogger(__name__)
# A failed write that was saved in its turn would never end.
console_only_logger = logging.getLogger(f"{__name__}.console_only")

SECONDS_BETWEEN_LOG_WRITES = 2.0
MAX_RECORDS_PER_WRITE = 100
MAX_QUEUED_RECORDS = 10_000
# At a stop; Docker kills the application 10 seconds after asking it to stop.
SECONDS_FOR_LAST_WRITES = 5.0
# SQLAlchemy's lines would come from the writes themselves.
UNSAVED_LOGS = (logging.Filter("sqlalchemy"), logging.Filter(console_only_logger.name))

traceback_formatter = logging.Formatter()


def should_save(record: logging.LogRecord) -> bool:
    return not any(unsaved.filter(record) for unsaved in UNSAVED_LOGS)


def to_stored_log_record(
    *, record: logging.LogRecord, scan_id: int | None
) -> StoredLogRecord:
    trace: str | None = None
    if record.exc_info:
        # The console's handler has left its text there.
        trace = record.exc_text or traceback_formatter.formatException(record.exc_info)
    return StoredLogRecord(
        created_at=datetime.fromtimestamp(record.created, UTC),
        level=record.levelname,
        logger=record.name,
        location=f"{record.filename}:{record.lineno}",
        message=storable_text(record.getMessage()),
        traceback=None if trace is None else storable_text(trace),
        scan_id=scan_id,
    )


class LogQueueHandler(logging.Handler):
    """Keeps the records from INFO up in memory; a full queue loses its oldest.

    discord.py's heartbeat logs from a thread of its own, so what takes records off holds
    the handler's lock, as `logging` does around `emit`.
    """

    def __init__(self) -> None:
        super().__init__(level=logging.INFO)
        self.addFilter(should_save)
        self.__queue: deque[StoredLogRecord] = deque(maxlen=MAX_QUEUED_RECORDS)
        self.__dropped_count = 0

    def emit(self, record: logging.LogRecord) -> None:
        # As every handler of the standard library: logging never raises.
        try:
            stored = to_stored_log_record(record=record, scan_id=current_scan_id.get())
        except Exception:
            self.handleError(record)
            return
        if len(self.__queue) == MAX_QUEUED_RECORDS:
            self.__dropped_count += 1
        self.__queue.append(stored)

    def take_batch(self) -> list[StoredLogRecord]:
        """The oldest records, off the queue."""
        self.acquire()
        try:
            batch_size = min(len(self.__queue), MAX_RECORDS_PER_WRITE)
            return [self.__queue.popleft() for _ in range(batch_size)]
        finally:
            self.release()

    def take_dropped_count(self) -> int:
        """How many were lost since this was last asked."""
        self.acquire()
        try:
            dropped_count = self.__dropped_count
            self.__dropped_count = 0
            return dropped_count
        finally:
            self.release()


class LogWriter:
    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        log_repository: LogRepositoryProtocol,
        seconds_between_writes: float = SECONDS_BETWEEN_LOG_WRITES,
    ) -> None:
        self.__session_factory = session_factory
        self.__log_repository = log_repository
        self.__seconds_between_writes = seconds_between_writes

    @asynccontextmanager
    async def running(self) -> AsyncGenerator[None]:
        """Save what is logged inside the block; its last lines before it ends."""
        root_logger = logging.getLogger()
        handler = LogQueueHandler()
        root_logger.addHandler(handler)
        stopping = asyncio.Event()
        writing = asyncio.create_task(
            self.__write_until(stopping=stopping, handler=handler), name="log-writer"
        )
        try:
            yield
        finally:
            stopping.set()
            try:
                # A database that does not answer must not keep the application running.
                async with asyncio.timeout(SECONDS_FOR_LAST_WRITES):
                    await writing
            except TimeoutError:
                console_only_logger.error(
                    "The last log records may be missing: saving them took over %g seconds",
                    SECONDS_FOR_LAST_WRITES,
                )
            finally:
                root_logger.removeHandler(handler)

    async def __write_until(
        self, *, stopping: asyncio.Event, handler: LogQueueHandler
    ) -> None:
        is_stopping = False
        while not is_stopping:
            with suppress(TimeoutError):
                async with asyncio.timeout(self.__seconds_between_writes):
                    is_stopping = await stopping.wait()
            await self.__write_queued(handler)

    async def __write_queued(self, handler: LogQueueHandler) -> None:
        while batch := handler.take_batch():
            try:
                await self.__write(batch)
            except Exception as error:
                console_only_logger.error(
                    "%d log records not saved: %s",
                    len(batch),
                    describe_exception(collect_chain(error)[-1]),
                )
            # Not before: the batch has made room in the queue for this line itself.
            if dropped_count := handler.take_dropped_count():
                logger.warning(
                    "Log queue was full: %d records only in the console", dropped_count
                )

    async def __write(self, batch: list[StoredLogRecord]) -> None:
        async with self.__session_factory() as session:
            self.__log_repository.add_all(session=session, records=batch)
            await session.commit()
