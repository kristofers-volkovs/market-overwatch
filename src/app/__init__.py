"""Use cases (services): the only layer that coordinates db, scrapers and configs. Return DTOs only."""

from src.app.dto import CsvFile, ScanStats, ScrapeStarted, StatusReport
from src.app.exceptions import InvalidScrapeUrlError, ScrapeAlreadyRunningError
from src.app.scrape_service import ScrapeService
from src.app.status_service import StatusService

__all__ = [
    "CsvFile",
    "InvalidScrapeUrlError",
    "ScanStats",
    "ScrapeAlreadyRunningError",
    "ScrapeService",
    "ScrapeStarted",
    "StatusReport",
    "StatusService",
]
