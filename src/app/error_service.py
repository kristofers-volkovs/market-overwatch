"""Saves every caught error under an id, and gives the saved ones back."""

from collections.abc import Callable
from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.app.clock import utc_now
from src.app.dto import ErrorDetails, ErrorPage, ErrorSummary
from src.app.exceptions import ErrorNotFoundError
from src.app.paging import page_position
from src.configs import (
    describe_exception,
    handle_error,
    render_error,
    without_home_directory,
)
from src.db import StoredError
from src.db.repositories.protocols import ErrorRepositoryProtocol

ERRORS_PER_PAGE = 5


def storable_text(text: str) -> str:
    """The text without what PostgreSQL refuses: NUL characters and lone surrogates."""
    encodable = text.encode("utf-8", errors="backslashreplace").decode("utf-8")
    return encodable.replace("\x00", "\\x00")


class ErrorService:
    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        error_repository: ErrorRepositoryProtocol,
        now: Callable[[], datetime] = utc_now,
    ) -> None:
        self.__session_factory = session_factory
        self.__error_repository = error_repository
        self.__now = now

    async def save(
        self, *, error: Exception, scan_id: int | None = None
    ) -> UUID | None:
        """Log the error and save it; its id, or None when only the log has it.

        Never raises an `Exception`: the database itself may be what broke.
        """
        error_id = uuid4()
        handle_error(error, error_id=error_id)
        error_type = type(error).__name__
        message = describe_exception(error).removeprefix(f"{error_type}: ")
        try:
            async with self.__session_factory() as session:
                await self.__error_repository.add(
                    session=session,
                    instance=StoredError(
                        id=error_id,
                        scan_id=scan_id,
                        error_type=error_type,
                        message=storable_text(without_home_directory(message)),
                        stack_trace=storable_text(render_error(error)),
                        created_at=self.__now(),
                    ),
                )
                await session.commit()
        except Exception as save_error:
            handle_error(save_error)
            return None
        return error_id

    async def list_for_scan(self, *, scan_id: int, page_number: int) -> ErrorPage:
        """The scan's errors, first one first; `page_number` clamped into 1..page_count."""
        async with self.__session_factory() as session:
            position = page_position(
                item_count=await self.__error_repository.count_for_scan(
                    session=session, scan_id=scan_id
                ),
                page_size=ERRORS_PER_PAGE,
                page_number=page_number,
            )
            stored_errors = await self.__error_repository.list_for_scan(
                session=session,
                scan_id=scan_id,
                offset=position.offset,
                limit=ERRORS_PER_PAGE,
            )
        return ErrorPage(
            scan_id=scan_id,
            errors=tuple(
                ErrorSummary(
                    error_id=stored.id,
                    error_type=stored.error_type,
                    message=stored.message,
                )
                for stored in stored_errors
            ),
            page_number=position.page_number,
            page_count=position.page_count,
        )

    async def get(self, *, error_id: UUID) -> ErrorDetails:
        async with self.__session_factory() as session:
            stored = await self.__error_repository.get_by_id(
                session=session, row_id=error_id
            )
        if stored is None:
            raise ErrorNotFoundError(f"no saved error {error_id}")
        return ErrorDetails(
            error_id=stored.id,
            error_type=stored.error_type,
            message=stored.message,
            stack_trace=stored.stack_trace,
            created_at=stored.created_at,
        )
