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
    StoredProduct,
)
from src.db.repositories import (
    ErrorRepository,
    OverwatchTargetRepository,
    ProductRepository,
    ReadRepository,
    ScanRepository,
    SnapshotRepository,
)

__all__ = [
    "ErrorRepository",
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
    "Snapshot",
    "SnapshotRepository",
    "StorageError",
    "StoredError",
    "StoredProduct",
    "build_engine",
    "build_session_factory",
    "run_migrations",
    "wait_for_database",
]
