"""Persistence-layer errors."""

from src.configs import BaseAppError


class StorageError(BaseAppError):
    """The database could not be reached or a persistence operation failed."""


class MigrationError(BaseAppError):
    """Applying Alembic migrations failed."""
