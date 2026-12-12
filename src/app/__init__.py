"""Use cases (services): the only layer that coordinates db, scrapers and configs. Return DTOs only."""

from src.app.dto import (
    ChoiceMatch,
    CsvFile,
    FilterForm,
    OverwatchTargetAdded,
    OverwatchTargetPage,
    OverwatchTargetSummary,
    ScanStats,
    ScrapeStarted,
    StatusReport,
    TargetCsv,
    TargetScanStats,
)
from src.app.exceptions import (
    DuplicateTargetError,
    FilterFormError,
    FilterInputError,
    InvalidScrapeTargetError,
    ScanAlreadyQueuedError,
    TargetNotFoundError,
    UnknownSourceError,
)
from src.app.filter_input import (
    build_choice_value,
    build_range_value,
    build_text_value,
    filter_line,
    match_choice,
)
from src.app.listing import SKIP_DUPLICATE, error_line
from src.app.overwatch_service import TARGETS_PER_PAGE, OverwatchService
from src.app.scan_common import MAX_PAGES, filter_lines
from src.app.scan_queue import SCAN_QUEUE_TASK_NAME, ScanQueue
from src.app.scrape_service import ScrapeService
from src.app.scraper_registry import ScraperRegistry
from src.app.status_service import StatusService
from src.app.stored_rows import scan_target_from_row
from src.app.target_resolver import TargetResolver
from src.app.target_scan_service import TargetScanService

__all__ = [
    "MAX_PAGES",
    "SCAN_QUEUE_TASK_NAME",
    "SKIP_DUPLICATE",
    "TARGETS_PER_PAGE",
    "ChoiceMatch",
    "CsvFile",
    "DuplicateTargetError",
    "FilterForm",
    "FilterFormError",
    "FilterInputError",
    "InvalidScrapeTargetError",
    "OverwatchService",
    "OverwatchTargetAdded",
    "OverwatchTargetPage",
    "OverwatchTargetSummary",
    "ScanAlreadyQueuedError",
    "ScanQueue",
    "ScanStats",
    "ScrapeService",
    "ScrapeStarted",
    "ScraperRegistry",
    "StatusReport",
    "StatusService",
    "TargetCsv",
    "TargetNotFoundError",
    "TargetResolver",
    "TargetScanService",
    "TargetScanStats",
    "UnknownSourceError",
    "build_choice_value",
    "build_range_value",
    "build_text_value",
    "error_line",
    "filter_line",
    "filter_lines",
    "match_choice",
    "scan_target_from_row",
]
