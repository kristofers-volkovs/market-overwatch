"""Application error hierarchy, error-context notes and the single error renderer."""

import logging
import os
import re
import traceback
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from uuid import UUID

logger = logging.getLogger(__name__)

PROJECT_DIRECTORY = Path(__file__).resolve().parents[2]


class BaseAppError(Exception):
    """Root of every error the application raises deliberately."""

    def __init__(self, msg: str) -> None:
        super().__init__(msg)
        self.msg = msg

    def compose_message(self) -> str:
        return f"{type(self).__name__}: {self.msg}"


@contextmanager
def error_context(message: str, **fields: object) -> Generator[None]:
    """Note `message | key=value ...` on any Exception leaving the block, then re-raise it."""
    try:
        yield
    except Exception as exc:
        field_parts = [f"{key}={value}" for key, value in fields.items()]
        exc.add_note(" | ".join([message, *field_parts]))
        raise


def collect_chain(exc: BaseException) -> list[BaseException]:
    """Return `exc` followed by its causes, outermost first, root cause last."""
    chain: list[BaseException] = []
    seen: set[int] = set()
    current: BaseException | None = exc
    while current is not None and id(current) not in seen:
        chain.append(current)
        seen.add(id(current))
        following = current.__cause__
        if following is None and not current.__suppress_context__:
            following = current.__context__
        current = following
    return chain


def describe_exception(exc: BaseException) -> str:
    """One-line description: compose_message() for a BaseAppError, else 'Type: text'."""
    try:
        if isinstance(exc, BaseAppError):
            return exc.compose_message()
        text = str(exc)
    except Exception:
        # As the traceback module writes it.
        text = "<exception str() failed>"
    return f"{type(exc).__name__}: {text}"


def log_error_at_raise_site(*, link: BaseException, message: str) -> None:
    """Log `message` at ERROR with the record's location set to where `link` was raised."""
    if link.__traceback__ is None:
        logger.error("%s", message)
        return
    if not logger.isEnabledFor(logging.ERROR):
        return
    raise_site = traceback.extract_tb(link.__traceback__)[-1]
    record = logger.makeRecord(
        name=logger.name,
        level=logging.ERROR,
        fn=raise_site.filename,
        lno=raise_site.lineno or 0,
        msg="%s",
        args=(message,),
        exc_info=None,
        func=raise_site.name,
    )
    logger.handle(record)


def describe_chain(error: BaseException) -> list[tuple[BaseException, str]]:
    """Per chain link its description and then its context notes, each line with its link."""
    lines: list[tuple[BaseException, str]] = []
    for index, link in enumerate(collect_chain(error)):
        if index == 0:
            heading = describe_exception(link)
            note_indent = "  "
        else:
            heading = f"  caused by [{index}] {describe_exception(link)}"
            note_indent = "    "
        lines.append((link, heading))
        notes: list[str] = getattr(link, "__notes__", [])
        lines += [(link, f"{note_indent}while {note}") for note in reversed(notes)]
    return lines


def render_error(error: BaseException) -> str:
    """The chain as `handle_error` logs it, then the trace with every traceback.

    Paths start at the project or at `~`: they are shown in Discord, and the full ones
    name the machine's user.
    """
    chain = "\n".join(line for _, line in describe_chain(error))
    trace = "".join(traceback.format_exception(error))
    # Only where a path starts: in Docker the project is `/app`, as in `src/app/`.
    trace = trace.replace(f'File "{PROJECT_DIRECTORY}/', 'File "')
    return without_home_directory(f"{chain}\n\n{trace}")


def without_home_directory(text: str) -> str:
    """The text with `~` for the home directory, which names the machine's user."""
    home_directory = os.path.expanduser("~")  # never raises
    # A user without a home of its own has `/`.
    if home_directory == "/":
        return text
    # Whole names only: neither `/home/anna` for `/home/ann` nor `src/app` for `/app`.
    return re.sub(rf"(?<![\w.~-]){re.escape(home_directory)}(?![\w.-])", "~", text)


def handle_error(error: Exception, *, error_id: UUID | None = None) -> None:
    """Log the chain and its context notes at ERROR, then the trace (DEBUG if expected).

    `error_id` is the id the error is saved under; it opens the first line.
    """
    for index, (link, line) in enumerate(describe_chain(error)):
        is_marked = index == 0 and error_id is not None
        log_error_at_raise_site(
            link=link, message=f"[{error_id}] {line}" if is_marked else line
        )
    trace_level = logging.DEBUG if isinstance(error, BaseAppError) else logging.ERROR
    logger.log(trace_level, "Trace:", exc_info=error)
