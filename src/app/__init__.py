"""Use cases (services): the only layer that coordinates db, scrapers and configs. Return DTOs only."""

from src.app.dto import (
    CsvFile,
    DescribedTarget,
    ErrorDetails,
    ErrorPage,
    ErrorSummary,
    FilterForm,
    OverwatchTargetAdded,
    OverwatchTargetPage,
    OverwatchTargetSummary,
    ScanPage,
    ScanStats,
    ScanSummary,
    ScrapeStarted,
    ScrapeStats,
    SettingSummary,
    StatusReport,
    TargetCsv,
)
from src.app.error_service import ErrorService
from src.app.exceptions import (
    DuplicateTargetError,
    ErrorNotFoundError,
    FilterFormError,
    FilterInputError,
    InvalidScrapeTargetError,
    ScanAlreadyQueuedError,
    SettingInputError,
    TargetNotFoundError,
    UnknownSourceError,
)
from src.app.filter_input import (
    build_choice_value,
    build_matched_choice_value,
    build_range_value,
    build_text_value,
    filter_line,
)
from src.app.listing import MAX_PAGES, SKIP_DUPLICATE
from src.app.log_cleaner import LogCleaner
from src.app.log_writer import LogWriter
from src.app.overwatch_service import OverwatchService
from src.app.scan_pool import (
    MAX_RUNNING_SCANS,
    SCAN_WORKER_TASK_NAME_PREFIX,
    ScanPool,
)
from src.app.scan_recorder import ScanRecorder
from src.app.scan_report_service import ScanReportService
from src.app.scan_scheduler import SECONDS_BETWEEN_SCHEDULER_WAKES, ScanScheduler
from src.app.scrape_service import ScrapeService
from src.app.scraper_registry import ScraperRegistry
from src.app.setting_declarations import SettingKey
from src.app.settings_service import SettingsService
from src.app.status_service import StatusService
from src.app.target_resolver import TargetResolver
from src.app.target_scan_service import TargetScanService
from src.db import ScanKind, ScanStatus

__all__ = [
    "MAX_PAGES",
    "MAX_RUNNING_SCANS",
    "SCAN_WORKER_TASK_NAME_PREFIX",
    "SECONDS_BETWEEN_SCHEDULER_WAKES",
    "SKIP_DUPLICATE",
    "CsvFile",
    "DescribedTarget",
    "DuplicateTargetError",
    "ErrorDetails",
    "ErrorNotFoundError",
    "ErrorPage",
    "ErrorService",
    "ErrorSummary",
    "FilterForm",
    "FilterFormError",
    "FilterInputError",
    "InvalidScrapeTargetError",
    "LogCleaner",
    "LogWriter",
    "OverwatchService",
    "OverwatchTargetAdded",
    "OverwatchTargetPage",
    "OverwatchTargetSummary",
    "ScanAlreadyQueuedError",
    "ScanKind",
    "ScanPage",
    "ScanPool",
    "ScanRecorder",
    "ScanReportService",
    "ScanScheduler",
    "ScanStats",
    "ScanStatus",
    "ScanSummary",
    "ScrapeService",
    "ScrapeStarted",
    "ScrapeStats",
    "ScraperRegistry",
    "SettingInputError",
    "SettingKey",
    "SettingSummary",
    "SettingsService",
    "StatusReport",
    "StatusService",
    "TargetCsv",
    "TargetNotFoundError",
    "TargetResolver",
    "TargetScanService",
    "UnknownSourceError",
    "build_choice_value",
    "build_matched_choice_value",
    "build_range_value",
    "build_text_value",
    "filter_line",
]
