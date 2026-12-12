"""What a scrape and a target scan share: the page cap, the clock and the filter text."""

from datetime import UTC, datetime

from src.app.filter_input import filter_line
from src.scrapers.protocols import ScanTarget

MAX_PAGES = 20


def utc_now() -> datetime:
    return datetime.now(UTC)


def filter_lines(*, target: ScanTarget) -> tuple[str, ...]:
    return tuple(
        filter_line(filter_value=filter_value) for filter_value in target.filters
    )


def filters_log_text(*, target: ScanTarget) -> str:
    lines = filter_lines(target=target)
    return f"[{'; '.join(lines)}]" if lines else "none"
