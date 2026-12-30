"""PostgreSQL access: engine, session factory, migrations, ORM models and repositories."""

from src.db.engine import (
    build_engine,
    build_session_factory,
    wait_for_database,
)
from src.db.exceptions import MigrationError, StorageError
from src.db.migrate import run_migrations
from src.db.models import (
    OverwatchTarget,
    Read,
    Scan,
    ScanKind,
    ScanStatus,
    Snapshot,
    StoredError,
    StoredLogRecord,
    StoredProduct,
    StoredSetting,
)
from src.db.repositories import (
    ErrorRepository,
    LatestScanStarts,
    LogRepository,
    OverwatchTargetRepository,
    ProductRepository,
    ReadRepository,
    ScanRepository,
    SettingRepository,
    SnapshotRepository,
)

__all__ = [
    "ErrorRepository",
    "LatestScanStarts",
    "LogRepository",
    "MigrationError",
    "OverwatchTarget",
    "OverwatchTargetRepository",
    "ProductRepository",
    "Read",
    "ReadRepository",
    "Scan",
    "ScanKind",
    "ScanRepository",
    "ScanStatus",
    "SettingRepository",
    "Snapshot",
    "SnapshotRepository",
    "StorageError",
    "StoredError",
    "StoredLogRecord",
    "StoredProduct",
    "StoredSetting",
    "build_engine",
    "build_session_factory",
    "run_migrations",
    "wait_for_database",
]
