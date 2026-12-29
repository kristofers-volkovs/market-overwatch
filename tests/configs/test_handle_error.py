import json
import logging
import traceback
from pathlib import Path
from uuid import UUID

import pytest

from src.configs import error_context, handle_error, render_error
from src.db import StorageError

TEST_FILE_NAME = Path(__file__).name


def raise_storage_error() -> None:
    try:
        with error_context("connecting", host="db"):
            raise OSError("connection refused")
    except OSError as exc:
        raise StorageError("database unreachable") from exc


@pytest.fixture
def storage_error() -> StorageError:
    """A typed error with a noted cause, raised through two nested contexts."""
    with (
        pytest.raises(StorageError) as exc_info,
        error_context("starting app"),
        error_context("waiting for PostgreSQL", attempts=2),
    ):
        raise_storage_error()
    return exc_info.value


def error_records(caplog: pytest.LogCaptureFixture) -> list[logging.LogRecord]:
    return [record for record in caplog.records if record.levelno == logging.ERROR]


def trace_record(caplog: pytest.LogCaptureFixture) -> logging.LogRecord:
    traces = [record for record in caplog.records if record.getMessage() == "Trace:"]
    assert len(traces) == 1
    return traces[0]


class TestHandleError:
    def test_logs_chain_with_notes_outermost_first(
        self, caplog: pytest.LogCaptureFixture, storage_error: StorageError
    ) -> None:
        caplog.set_level(logging.DEBUG)

        handle_error(storage_error)

        assert [record.getMessage() for record in error_records(caplog)] == [
            "StorageError: database unreachable",
            "  while starting app",
            "  while waiting for PostgreSQL | attempts=2",
            "  caused by [1] OSError: connection refused",
            "    while connecting | host=db",
        ]

    def test_error_lines_report_the_raise_site(
        self, caplog: pytest.LogCaptureFixture, storage_error: StorageError
    ) -> None:
        caplog.set_level(logging.DEBUG)

        handle_error(storage_error)

        records = error_records(caplog)
        assert records
        assert {record.filename for record in records} == {TEST_FILE_NAME}
        assert {record.funcName for record in records} == {"raise_storage_error"}

    def test_app_error_trace_goes_to_debug(
        self, caplog: pytest.LogCaptureFixture, storage_error: StorageError
    ) -> None:
        caplog.set_level(logging.DEBUG)

        handle_error(storage_error)

        trace = trace_record(caplog)
        assert trace.levelno == logging.DEBUG
        assert trace.exc_info is not None
        assert all(record.exc_info is None for record in error_records(caplog))

    def test_unexpected_error_trace_goes_to_error(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        caplog.set_level(logging.DEBUG)
        with pytest.raises(TypeError) as exc_info, error_context("adding numbers"):
            raise TypeError("unsupported operand")

        handle_error(exc_info.value)

        trace = trace_record(caplog)
        assert trace.levelno == logging.ERROR
        assert trace.exc_info is not None

    def test_trace_includes_the_head_exception(
        self, caplog: pytest.LogCaptureFixture, storage_error: StorageError
    ) -> None:
        caplog.set_level(logging.DEBUG)

        handle_error(storage_error)

        exc_info = trace_record(caplog).exc_info
        assert exc_info is not None
        trace_text = logging.Formatter().formatException(exc_info)
        assert "StorageError: database unreachable" in trace_text
        assert "OSError: connection refused" in trace_text

    def test_handles_an_exception_that_was_never_raised(
        self, caplog: pytest.LogCaptureFixture
    ) -> None:
        caplog.set_level(logging.DEBUG)

        handle_error(StorageError("never raised"))

        assert [record.getMessage() for record in error_records(caplog)] == [
            "StorageError: never raised"
        ]
        assert trace_record(caplog).levelno == logging.DEBUG

    def test_the_id_an_error_is_saved_under_opens_the_first_line(
        self, caplog: pytest.LogCaptureFixture, storage_error: StorageError
    ) -> None:
        handle_error(storage_error, error_id=UUID(int=7))

        first, second, *_ = error_records(caplog)
        assert first.getMessage() == (
            "[00000000-0000-0000-0000-000000000007] StorageError: database unreachable"
        )
        assert second.getMessage() == "  while starting app"


class TestRenderError:
    def test_names_no_home_directory(self) -> None:
        with pytest.raises(json.JSONDecodeError) as raised:
            json.loads("{")

        rendered = render_error(raised.value)

        assert "json/decoder.py" in rendered
        assert str(Path.home()) not in rendered

    @pytest.mark.parametrize(
        ("home", "text", "shown"),
        [
            ("/home/ann", "no '/home/ann/x'", "no '~/x'"),
            ("/home/ann", "path=/home/ann", "path=~"),
            ("/home/ann", "/home/anna/x", "/home/anna/x"),
            ("/app", "src/app/x.py and /app/x", "src/app/x.py and ~/x"),
            ("/", "https://www.ss.lv/a.html", "https://www.ss.lv/a.html"),
        ],
    )
    def test_an_errors_own_text_and_notes_name_no_home_directory(
        self, monkeypatch: pytest.MonkeyPatch, home: str, text: str, shown: str
    ) -> None:
        monkeypatch.setenv("HOME", home)
        error = StorageError(text)
        error.add_note(f"reading {text}")

        rendered = render_error(error)

        assert rendered.startswith(f"StorageError: {shown}\n  while reading {shown}\n")

    def test_the_project_is_cut_only_from_the_start_of_a_path(
        self, monkeypatch: pytest.MonkeyPatch, storage_error: StorageError
    ) -> None:
        """In Docker the project is `/app`, and `src/app/` is in most paths."""
        monkeypatch.setattr("src.configs.exceptions.PROJECT_DIRECTORY", Path("/app"))
        monkeypatch.setattr(
            traceback,
            "format_exception",
            lambda _error: ['  File "/app/src/app/scan_pool.py", line 1\n'],
        )

        assert 'File "src/app/scan_pool.py", line 1' in render_error(storage_error)

    def test_has_the_logged_chain_and_every_traceback(
        self, storage_error: StorageError
    ) -> None:
        chain, _, trace = render_error(storage_error).partition("\n\n")

        assert chain.splitlines() == [
            "StorageError: database unreachable",
            "  while starting app",
            "  while waiting for PostgreSQL | attempts=2",
            "  caused by [1] OSError: connection refused",
            "    while connecting | host=db",
        ]
        assert trace.count("Traceback (most recent call last)") == 2
        assert 'File "tests/configs/test_handle_error.py", line' in trace
