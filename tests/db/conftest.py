"""Repository-test builders: each fixture adds one row through `session` and flushes."""

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from src.db import (
    OverwatchTarget,
    Read,
    Scan,
    ScanKind,
    ScanStatus,
    Snapshot,
    StoredProduct,
)

FIXED_NOW = datetime(2026, 12, 12, 10, 30, tzinfo=UTC)

type AddTarget = Callable[..., Awaitable[OverwatchTarget]]
type AddProduct = Callable[..., Awaitable[StoredProduct]]
type AddSnapshot = Callable[..., Awaitable[Snapshot]]
type AddScan = Callable[..., Awaitable[Scan]]
type AddRead = Callable[..., Awaitable[Read]]


@pytest.fixture
def add_target(session: AsyncSession) -> AddTarget:
    async def add(
        *, created_at: datetime = FIXED_NOW, is_deleted: bool = False
    ) -> OverwatchTarget:
        target = OverwatchTarget(
            source="sslv",
            category_path="electronics/computers/completing-pc/video",
            display_url="https://www.ss.lv/lv/electronics/computers/completing-pc/video/sell/",
            search="",
            filters=[],
            payload={
                "list_url": "https://www.ss.lv/lv/electronics/computers/completing-pc/video/sell/"
            },
            created_at=created_at,
            is_deleted=is_deleted,
            deleted_at=FIXED_NOW if is_deleted else None,
        )
        session.add(target)
        await session.flush()
        return target

    return add


@pytest.fixture
def add_product(session: AsyncSession) -> AddProduct:
    async def add(*, source: str = "sslv", source_id: str = "abc123") -> StoredProduct:
        product = StoredProduct(
            source=source,
            source_id=source_id,
            url=f"https://www.ss.lv/msg/lv/electronics/{source_id}.html",
            category_path="electronics/computers/completing-pc/video",
            first_seen_at=FIXED_NOW,
        )
        session.add(product)
        await session.flush()
        return product

    return add


@pytest.fixture
def add_snapshot(session: AsyncSession) -> AddSnapshot:
    async def add(
        *, product: StoredProduct, price: Decimal = Decimal("250")
    ) -> Snapshot:
        snapshot = Snapshot(
            product_id=product.id,
            title="RTX 3060, strādā",
            description="Pārdodu video karti.",
            price=price,
            currency="EUR",
            raw_fields=[],
            row_fields=[{"key": "", "label": "Cena", "value": f"{price} €"}],
            created_at=FIXED_NOW,
        )
        session.add(snapshot)
        await session.flush()
        return snapshot

    return add


@pytest.fixture
def add_scan(session: AsyncSession) -> AddScan:
    async def add(
        *,
        target: OverwatchTarget | None,
        status: ScanStatus = ScanStatus.RUNNING,
        finished_at: datetime | None = None,
    ) -> Scan:
        scan = Scan(
            target_id=None if target is None else target.id,
            kind=ScanKind.DEEP,
            status=status,
            stats={},
            started_at=FIXED_NOW,
            finished_at=finished_at,
        )
        session.add(scan)
        await session.flush()
        return scan

    return add


@pytest.fixture
def add_read(session: AsyncSession) -> AddRead:
    async def add(*, snapshot: Snapshot, scan: Scan) -> Read:
        read = Read(
            product_id=snapshot.product_id,
            snapshot_id=snapshot.id,
            scan_id=scan.id,
            read_at=FIXED_NOW,
        )
        session.add(read)
        await session.flush()
        return read

    return add
