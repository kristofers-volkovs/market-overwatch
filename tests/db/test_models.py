from datetime import UTC, datetime
from decimal import Decimal

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.db import (
    OverwatchTarget,
    Read,
    Scan,
    ScanKind,
    ScanStatus,
    Snapshot,
    StoredProduct,
)

NOW = datetime(2026, 12, 12, 10, 30, tzinfo=UTC)
TABLES_QUERY = text(
    "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'"
)


def build_product(*, source: str = "sslv", source_id: str = "abc123") -> StoredProduct:
    return StoredProduct(
        source=source,
        source_id=source_id,
        url=f"https://www.ss.lv/msg/lv/electronics/{source_id}.html",
        category_path="electronics/computers/completing-pc/video",
        first_seen_at=NOW,
    )


def build_snapshot(
    *,
    product_id: int,
    price: Decimal = Decimal("250"),
    raw_fields: list[dict[str, str]] | None = None,
) -> Snapshot:
    return Snapshot(
        product_id=product_id,
        title="RTX 3060, strādā",
        description="Pārdodu video karti.",
        price=price,
        currency="EUR",
        raw_fields=raw_fields or [],
        row_fields=[{"key": "", "label": "Cena", "value": "250 €"}],
        created_at=NOW,
    )


def build_target(*, filters: list[dict[str, str | None]]) -> OverwatchTarget:
    return OverwatchTarget(
        source="sslv",
        category_path="electronics/computers/completing-pc/video",
        display_url="https://www.ss.lv/lv/electronics/computers/completing-pc/video/",
        search="",
        filters=filters,
        payload={"list_url": "https://www.ss.lv/lv/electronics/computers/video/"},
        created_at=NOW,
        is_deleted=False,
    )


def build_scan(*, target_id: int | None) -> Scan:
    return Scan(
        target_id=target_id,
        kind=ScanKind.DEEP,
        status=ScanStatus.RUNNING,
        stats={},
        started_at=NOW,
    )


class TestModels:
    async def test_tables_exist(self, session: AsyncSession) -> None:
        tables = set((await session.scalars(TABLES_QUERY)).all())

        assert tables == {
            "alembic_version",
            "overwatch_targets",
            "products",
            "snapshots",
            "reads",
            "scans",
        }

    async def test_product_is_unique_by_source_and_source_id(
        self, session: AsyncSession
    ) -> None:
        session.add(build_product(source="sslv", source_id="abc123"))
        session.add(build_product(source="other", source_id="abc123"))
        await session.flush()

        session.add(build_product(source="sslv", source_id="abc123"))
        with pytest.raises(IntegrityError):
            await session.flush()

    @pytest.mark.parametrize(
        "price", [Decimal("326830"), Decimal("99.5"), Decimal("100.00")]
    )
    async def test_price_keeps_its_text(
        self,
        session: AsyncSession,
        session_factory: async_sessionmaker[AsyncSession],
        price: Decimal,
    ) -> None:
        product = build_product()
        session.add(product)
        await session.flush()
        snapshot = build_snapshot(product_id=product.id, price=price)
        session.add(snapshot)
        await session.commit()

        async with session_factory() as reader:
            stored_price = await reader.scalar(
                select(Snapshot.price).where(Snapshot.id == snapshot.id)
            )

        assert str(stored_price) == str(price)

    async def test_json_columns_round_trip(
        self,
        session: AsyncSession,
        session_factory: async_sessionmaker[AsyncSession],
    ) -> None:
        raw_fields = [
            {
                "key": "",
                "label": "Stāvoklis:",
                "value": 'lietota, "kā jauna"\nbez kastes',
            }
        ]
        filters: list[dict[str, str | None]] = [
            {
                "key": "topt[8][max]",
                "label": "Cena",
                "minimum": None,
                "maximum": "300",
                "value": None,
                "display": "Cena: līdz 300",
            }
        ]
        stats = {"new_products": 2, "errors": {"detail": ["HTTP 404"]}}
        target = build_target(filters=filters)
        product = build_product()
        session.add_all([target, product])
        await session.flush()
        snapshot = build_snapshot(product_id=product.id, raw_fields=raw_fields)
        scan = build_scan(target_id=target.id)
        scan.stats = stats
        session.add_all([snapshot, scan])
        await session.commit()

        async with session_factory() as reader:
            stored_target = await reader.get_one(OverwatchTarget, target.id)
            stored_snapshot = await reader.get_one(Snapshot, snapshot.id)
            stored_scan = await reader.get_one(Scan, scan.id)

        assert stored_snapshot.raw_fields == raw_fields
        assert stored_target.filters == filters
        assert stored_scan.stats == stats

    async def test_scan_target_is_optional(
        self,
        session: AsyncSession,
        session_factory: async_sessionmaker[AsyncSession],
    ) -> None:
        scan = build_scan(target_id=None)
        session.add(scan)
        await session.commit()

        async with session_factory() as reader:
            stored_scan = await reader.get_one(Scan, scan.id)

        assert stored_scan.target_id is None
        assert stored_scan.finished_at is None

    async def test_timestamps_are_timezone_aware(
        self,
        session: AsyncSession,
        session_factory: async_sessionmaker[AsyncSession],
    ) -> None:
        target = build_target(filters=[])
        target.is_deleted = True
        target.deleted_at = NOW
        product = build_product()
        session.add_all([target, product])
        await session.flush()
        snapshot = build_snapshot(product_id=product.id)
        scan = build_scan(target_id=target.id)
        scan.finished_at = NOW
        session.add_all([snapshot, scan])
        await session.flush()
        read = Read(
            product_id=product.id, snapshot_id=snapshot.id, scan_id=scan.id, read_at=NOW
        )
        session.add(read)
        await session.commit()

        async with session_factory() as reader:
            stored_target = await reader.get_one(OverwatchTarget, target.id)
            stored_product = await reader.get_one(StoredProduct, product.id)
            stored_snapshot = await reader.get_one(Snapshot, snapshot.id)
            stored_scan = await reader.get_one(Scan, scan.id)
            stored_read = await reader.get_one(Read, read.id)

        timestamps = [
            stored_target.created_at,
            stored_target.deleted_at,
            stored_product.first_seen_at,
            stored_snapshot.created_at,
            stored_scan.started_at,
            stored_scan.finished_at,
            stored_read.read_at,
        ]
        assert timestamps == [NOW] * len(timestamps)
        for timestamp in timestamps:
            assert timestamp is not None
            assert timestamp.utcoffset() is not None
