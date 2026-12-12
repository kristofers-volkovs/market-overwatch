"""Use cases (services): the only layer that coordinates db, scrapers and configs. Return DTOs only."""

from src.app.dto import (
    ChoiceMatch,
    CsvFile,
    FilterForm,
    ScanStats,
    ScrapeStarted,
    StatusReport,
)
from src.app.exceptions import (
    FilterFormError,
    FilterInputError,
    InvalidScrapeTargetError,
    ScrapeAlreadyRunningError,
    UnknownSourceError,
)
from src.app.filter_input import (
    build_choice_value,
    build_range_value,
    build_text_value,
    filter_line,
    match_choice,
)
from src.app.scrape_service import (
    MAX_PAGES,
    SCRAPE_TASK_NAME,
    SKIP_DUPLICATE,
    ScrapeService,
)
from src.app.scraper_registry import ScraperRegistry
from src.app.status_service import StatusService

__all__ = [
    "MAX_PAGES",
    "SCRAPE_TASK_NAME",
    "SKIP_DUPLICATE",
    "ChoiceMatch",
    "CsvFile",
    "FilterForm",
    "FilterFormError",
    "FilterInputError",
    "InvalidScrapeTargetError",
    "ScanStats",
    "ScrapeAlreadyRunningError",
    "ScrapeService",
    "ScrapeStarted",
    "ScraperRegistry",
    "StatusReport",
    "StatusService",
    "UnknownSourceError",
    "build_choice_value",
    "build_range_value",
    "build_text_value",
    "filter_line",
    "match_choice",
]
