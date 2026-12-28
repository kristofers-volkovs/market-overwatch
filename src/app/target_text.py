"""A scan target's search words and filters as text, for replies and the log."""

from src.app.filter_input import filter_line
from src.scrapers.protocols import ScanTarget


def filter_lines(*, target: ScanTarget) -> tuple[str, ...]:
    return tuple(
        filter_line(filter_value=filter_value) for filter_value in target.filters
    )


def filters_log_text(*, target: ScanTarget) -> str:
    lines = filter_lines(target=target)
    return f"[{'; '.join(lines)}]" if lines else "none"


def search_log_text(*, target: ScanTarget) -> str:
    return repr(target.search) if target.search else "none"
