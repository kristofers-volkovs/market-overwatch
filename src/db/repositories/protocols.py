"""Provider-owned repository Protocols, one per repository."""

from collections.abc import Sequence
from datetime import datetime
from typing import Any, Protocol

from sqlalchemy.ext.asyncio import AsyncSession

from src.db.models import (
    Base,
    OverwatchTarget,
    Read,
    Scan,
    ScanStatus,
    Snapshot,
    StoredProduct,
)


class RepositoryProtocol[ModelType: Base](Protocol):
    async def add(self, *, session: AsyncSession, instance: ModelType) -> ModelType: ...

    async def get_by_id(
        self, *, session: AsyncSession, row_id: int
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


class ReadRepositoryProtocol(RepositoryProtocol[Read], Protocol): ...


class ScanRepositoryProtocol(RepositoryProtocol[Scan], Protocol):
    async def complete(
        self,
        *,
        session: AsyncSession,
        scan: Scan,
        status: ScanStatus,
        stats: dict[str, Any],
        finished_at: datetime,
    ) -> None:
        """StorageError unless the scan is running."""
        ...

    async def last_finished_at_by_target(
        self, *, session: AsyncSession, target_ids: Sequence[int]
    ) -> dict[int, datetime]: ...
