"""Repositories: one per ORM model, stateless, session passed per call."""

from src.db.repositories.base import BaseRepository
from src.db.repositories.overwatch_targets import OverwatchTargetRepository
from src.db.repositories.products import ProductRepository
from src.db.repositories.reads import ReadRepository
from src.db.repositories.scans import ScanRepository
from src.db.repositories.snapshots import SnapshotRepository

__all__ = [
    "BaseRepository",
    "OverwatchTargetRepository",
    "ProductRepository",
    "ReadRepository",
    "ScanRepository",
    "SnapshotRepository",
]
