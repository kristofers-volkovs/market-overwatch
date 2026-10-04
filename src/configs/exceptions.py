"""Application error hierarchy and anyhow-style error context."""

import logging
import traceback
from collections.abc import Generator
from contextlib import contextmanager

logger = logging.getLogger(__name__)


class BaseAppError(Exception):
    """Root of every error the application raises deliberately."""

    def __init__(self, msg: str, *, exc: Exception | None = None) -> None:
        super().__init__(msg)
        self.msg = msg
        self.exc = exc
        if exc is not None:
            self.trace = "".join(traceback.format_exception(exc))
        else:
            self.trace = "".join(traceback.format_stack()[:-1])

    def compose_message(self) -> str:
        return f"{type(self).__name__}: {self.msg}"


class AppContext(BaseAppError):
    """Context frame added by error_context(); a label, never caught specifically."""


@contextmanager
def error_context(message: str) -> Generator[None]:
    """Re-raise any Exception from the block as `AppContext(message)` chained to it."""
    try:
        yield
    except Exception as exc:
        raise AppContext(message, exc=exc) from exc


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


def handle_app_error(exc: BaseAppError) -> None:
    """Log the error chain (head and numbered causes at ERROR, trace at DEBUG)."""
    chain = collect_chain(exc)
    logger.error("%s", describe_exception(chain[0]))
    for index, link in enumerate(chain[1:], start=1):
        logger.error("  caused by [%d] %s", index, describe_exception(link))
    logger.debug("Trace:\n%s", exc.trace)
