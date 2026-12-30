"""Repositories: one per ORM model, stateless, session passed per call."""

from src.db.repositories.errors import ErrorRepository
from src.db.repositories.logs import LogRepository
from src.db.repositories.overwatch_targets import OverwatchTargetRepository
from src.db.repositories.products import ProductRepository
from src.db.repositories.protocols import LatestScanStarts
from src.db.repositories.reads import ReadRepository
from src.db.repositories.scans import ScanRepository
from src.db.repositories.settings import SettingRepository
from src.db.repositories.snapshots import SnapshotRepository

__all__ = [
    "ErrorRepository",
    "LatestScanStarts",
    "LogRepository",
    "OverwatchTargetRepository",
    "ProductRepository",
    "ReadRepository",
    "ScanRepository",
    "SettingRepository",
    "SnapshotRepository",
]
