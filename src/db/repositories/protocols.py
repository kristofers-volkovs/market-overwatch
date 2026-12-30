"""Provider-owned repository Protocols, one per repository."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol
from uuid import UUID

from sqlalchemy.ext.asyncio import AsyncSession

from src.db.models import (
    Base,
    OverwatchTarget,
    Read,
    Scan,
    ScanStatus,
    Snapshot,
    StoredError,
    StoredLogRecord,
    StoredProduct,
    StoredSetting,
)


class RepositoryProtocol[ModelType: Base, IdType = int](Protocol):
    async def add(self, *, session: AsyncSession, instance: ModelType) -> ModelType: ...

    async def get_by_id(
        self, *, session: AsyncSession, row_id: IdType
    ) -> ModelType | None: ...


class OverwatchTargetRepositoryProtocol(RepositoryProtocol[OverwatchTarget], Protocol):
    async def list_active(self, *, session: AsyncSession) -> list[OverwatchTarget]: ...

    async def get_active(
        self, *, session: AsyncSession, target_id: int
    ) -> OverwatchTarget | None: ...

    async def mark_deleted(
        self, *, session: AsyncSession, target: OverwatchTarget, deleted_at: datetime
    ) -> None:
        """StorageError when the target is already deleted."""
        ...


class ProductRepositoryProtocol(RepositoryProtocol[StoredProduct], Protocol):
    async def get_by_source_id(
        self, *, session: AsyncSession, source: str, source_id: str
    ) -> StoredProduct | None: ...

    async def count_by_target(
        self, *, session: AsyncSession, target_ids: Sequence[int]
    ) -> dict[int, int]: ...


class SnapshotRepositoryProtocol(RepositoryProtocol[Snapshot], Protocol):
    async def get_latest(
        self, *, session: AsyncSession, product_id: int
    ) -> Snapshot | None: ...

    async def list_latest_for_target(
        self, *, session: AsyncSession, target_id: int
    ) -> list[tuple[StoredProduct, Snapshot]]: ...


class ReadRepositoryProtocol(RepositoryProtocol[Read], Protocol):
    async def last_read_at(
        self, *, session: AsyncSession, product_id: int
    ) -> datetime | None: ...


@dataclass(frozen=True, slots=True, kw_only=True)
class LatestScanStarts:
    """When a target's scans last started, by kind."""

    any_kind: datetime
    # None when no deep scan has started yet.
    deep: datetime | None


class ScanRepositoryProtocol(RepositoryProtocol[Scan], Protocol):
    """What changes one scan raises StorageError when the scan is gone or has ended."""

    async def write_progress(
        self,
        *,
        session: AsyncSession,
        scan_id: int,
        started_at: datetime,
        stats: dict[str, Any],
    ) -> None: ...

    async def complete(
        self,
        *,
        session: AsyncSession,
        scan_id: int,
        status: ScanStatus,
        stats: dict[str, Any],
        started_at: datetime,
        finished_at: datetime,
    ) -> None: ...

    async def delete_unended(self, *, session: AsyncSession, scan_id: int) -> None: ...

    async def interrupt_unended(
        self, *, session: AsyncSession, finished_at: datetime
    ) -> int: ...

    async def count_ended(
        self, *, session: AsyncSession, include_shallow: bool
    ) -> int: ...

    async def list_ended(
        self,
        *,
        session: AsyncSession,
        include_shallow: bool,
        offset: int,
        limit: int,
    ) -> list[Scan]: ...

    async def last_finished_at_by_target(
        self, *, session: AsyncSession, target_ids: Sequence[int]
    ) -> dict[int, datetime]: ...

    async def latest_starts_by_target(
        self, *, session: AsyncSession, target_ids: Sequence[int]
    ) -> dict[int, LatestScanStarts]: ...


class SettingRepositoryProtocol(RepositoryProtocol[StoredSetting, str], Protocol):
    async def list_all(self, *, session: AsyncSession) -> list[StoredSetting]: ...

    async def change_value(
        self, *, session: AsyncSession, key: str, value: int, updated_at: datetime
    ) -> None:
        """StorageError when no such setting is stored."""
        ...


class ErrorRepositoryProtocol(RepositoryProtocol[StoredError, UUID], Protocol):
    async def count_for_scan(self, *, session: AsyncSession, scan_id: int) -> int: ...

    async def list_for_scan(
        self, *, session: AsyncSession, scan_id: int, offset: int, limit: int
    ) -> list[StoredError]: ...


class LogRepositoryProtocol(RepositoryProtocol[StoredLogRecord], Protocol):
    def add_all(
        self, *, session: AsyncSession, records: Sequence[StoredLogRecord]
    ) -> None: ...

    async def delete_older_than(
        self, *, session: AsyncSession, created_before: datetime
    ) -> int: ...
