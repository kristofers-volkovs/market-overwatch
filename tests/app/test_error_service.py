from datetime import timedelta
from uuid import UUID

import pytest
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession

from src.app import ErrorNotFoundError, ErrorService
from src.configs import BaseAppError
from src.db import StoredError
from tests.app.conftest import table_rows
from tests.conftest import FIXED_NOW, AddStoredError, AddStoredScan


class UnreadableError(Exception):
    def __str__(self) -> str:
        raise ValueError("no text")


class UnreadableAppError(BaseAppError):
    def compose_message(self) -> str:
        raise ValueError("no text")


class TestErrorService:
    async def test_saves_the_chain_and_the_trace_under_the_logged_id(
        self,
        error_service: ErrorService,
        session: AsyncSession,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        try:
            try:
                raise OSError("connection refused")
            except OSError as cause:
                raise RuntimeError("page \x00 broke") from cause
        except RuntimeError as error:
            error_id = await error_service.save(error=error)

        [row] = await table_rows(session=session, table=StoredError.__table__)
        assert row["id"] == error_id
        assert row["scan_id"] is None
        assert row["error_type"] == "RuntimeError"
        assert row["message"] == "page \\x00 broke"
        assert row["created_at"] == FIXED_NOW
        assert "caused by [1] OSError: connection refused" in row["stack_trace"]
        assert "Traceback (most recent call last)" in row["stack_trace"]
        assert caplog.records[0].getMessage().startswith(f"[{error_id}] RuntimeError: ")

    async def test_an_error_that_cannot_be_saved_is_logged_only(
        self, error_service: ErrorService, caplog: pytest.LogCaptureFixture
    ) -> None:
        # No such scan.
        error_id = await error_service.save(error=ValueError("lost"), scan_id=999_999)

        assert error_id is None
        logged = [record.getMessage() for record in caplog.records]
        assert any(line.endswith("ValueError: lost") for line in logged)
        assert any(
            record.exc_info is not None
            and isinstance(record.exc_info[1], SQLAlchemyError)
            for record in caplog.records
        )

    async def test_pages_of_a_scans_errors(
        self,
        error_service: ErrorService,
        add_stored_scan: AddStoredScan,
        add_stored_error: AddStoredError,
    ) -> None:
        scan = await add_stored_scan(target=None)
        for number in range(6):
            await add_stored_error(
                scan=scan,
                message=f"error {number}",
                created_at=FIXED_NOW + timedelta(seconds=number),
            )
        await add_stored_error(scan=None, message="of no scan")

        first = await error_service.list_for_scan(scan_id=scan.id, page_number=1)
        last = await error_service.list_for_scan(scan_id=scan.id, page_number=9)

        assert [error.message for error in first.errors] == [
            f"error {number}" for number in range(5)
        ]
        assert (first.page_number, first.page_count) == (1, 2)
        assert [error.message for error in last.errors] == ["error 5"]
        assert last.page_number == 2

    async def test_one_error_in_full(
        self, error_service: ErrorService, add_stored_error: AddStoredError
    ) -> None:
        stored = await add_stored_error(scan=None)

        details = await error_service.get(error_id=stored.id)

        assert details.error_id == stored.id
        assert details.stack_trace == "Traceback of the error"
        assert details.created_at == FIXED_NOW
        with pytest.raises(ErrorNotFoundError):
            await error_service.get(error_id=UUID(int=0))

    @pytest.mark.parametrize("error_class", [UnreadableError, UnreadableAppError])
    async def test_an_error_without_a_readable_text_is_saved_too(
        self,
        error_service: ErrorService,
        session: AsyncSession,
        error_class: type[Exception],
    ) -> None:
        error_id = await error_service.save(error=error_class("text"))

        [row] = await table_rows(session=session, table=StoredError.__table__)
        assert row["id"] == error_id
        assert row["message"] == "<exception str() failed>"

    async def test_the_message_names_no_home_directory(
        self,
        error_service: ErrorService,
        session: AsyncSession,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setenv("HOME", "/home/ann")

        await error_service.save(error=ValueError("no /home/ann/x"))

        [row] = await table_rows(session=session, table=StoredError.__table__)
        assert row["message"] == "no ~/x"
