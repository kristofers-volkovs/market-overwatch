"""Application error hierarchy, error-context notes and the single error renderer."""

import logging
import traceback
from collections.abc import Generator
from contextlib import contextmanager

logger = logging.getLogger(__name__)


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
    if isinstance(exc, BaseAppError):
        return exc.compose_message()
    return f"{type(exc).__name__}: {exc}"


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


def handle_error(exc: Exception) -> None:
    """Log the chain and its context notes at ERROR, then the trace (DEBUG if expected)."""
    for index, link in enumerate(collect_chain(exc)):
        if index == 0:
            heading = describe_exception(link)
            note_indent = "  "
        else:
            heading = f"  caused by [{index}] {describe_exception(link)}"
            note_indent = "    "
        log_error_at_raise_site(link=link, message=heading)
        notes: list[str] = getattr(link, "__notes__", [])
        for note in reversed(notes):
            log_error_at_raise_site(link=link, message=f"{note_indent}while {note}")
    trace_level = logging.DEBUG if isinstance(exc, BaseAppError) else logging.ERROR
    logger.log(trace_level, "Trace:", exc_info=exc)
