import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from src.db import ProductRepository, StoredProduct
from tests.db.conftest import (
    FIXED_NOW,
    AddProduct,
    AddRead,
    AddScan,
    AddSnapshot,
    AddTarget,
)


@pytest.fixture
def repository() -> ProductRepository:
    return ProductRepository()


class TestGetBySourceId:
    async def test_finds_the_product(
        self,
        session: AsyncSession,
        repository: ProductRepository,
        add_product: AddProduct,
    ) -> None:
        product = await add_product(source="sslv", source_id="abc123")

        found = await repository.get_by_source_id(
            session=session, source="sslv", source_id="abc123"
        )

        assert found is product

    async def test_misses_an_unknown_id(
        self,
        session: AsyncSession,
        repository: ProductRepository,
        add_product: AddProduct,
    ) -> None:
        await add_product(source="sslv", source_id="abc123")

        found = await repository.get_by_source_id(
            session=session, source="sslv", source_id="xyz789"
        )

        assert found is None

    async def test_keeps_sources_apart(
        self,
        session: AsyncSession,
        repository: ProductRepository,
        add_product: AddProduct,
    ) -> None:
        await add_product(source="sslv", source_id="abc123")
        other = await add_product(source="other", source_id="abc123")

        found = await repository.get_by_source_id(
            session=session, source="other", source_id="abc123"
        )
        missing = await repository.get_by_source_id(
            session=session, source="third", source_id="abc123"
        )

        assert found is other
        assert missing is None

    async def test_add_flushes(
        self, session: AsyncSession, repository: ProductRepository
    ) -> None:
        product = StoredProduct(
            source="sslv",
            source_id="new1",
            url="https://www.ss.lv/msg/lv/electronics/new1.html",
            category_path="electronics",
            first_seen_at=FIXED_NOW,
        )

        added = await repository.add(session=session, instance=product)

        assert added is product
        assert product.id is not None


class TestCountByTarget:
    async def test_counts_distinct_products_per_target(
        self,
        session: AsyncSession,
        repository: ProductRepository,
        add_target: AddTarget,
        add_product: AddProduct,
        add_snapshot: AddSnapshot,
        add_scan: AddScan,
        add_read: AddRead,
    ) -> None:
        first_target = await add_target()
        second_target = await add_target()
        silent_target = await add_target()
        shared = await add_snapshot(product=await add_product(source_id="shared"))
        only_first = await add_snapshot(product=await add_product(source_id="first"))
        first_scan = await add_scan(target=first_target)
        later_first_scan = await add_scan(target=first_target)
        second_scan = await add_scan(target=second_target)
        await add_read(snapshot=shared, scan=first_scan)
        await add_read(snapshot=shared, scan=later_first_scan)
        await add_read(snapshot=only_first, scan=first_scan)
        await add_read(snapshot=shared, scan=second_scan)

        counts = await repository.count_by_target(
            session=session,
            target_ids=[first_target.id, second_target.id, silent_target.id],
        )

        assert counts == {first_target.id: 2, second_target.id: 1}

    async def test_leaves_out_targets_not_asked_for(
        self,
        session: AsyncSession,
        repository: ProductRepository,
        add_target: AddTarget,
        add_product: AddProduct,
        add_snapshot: AddSnapshot,
        add_scan: AddScan,
        add_read: AddRead,
    ) -> None:
        asked = await add_target()
        not_asked = await add_target()
        snapshot = await add_snapshot(product=await add_product())
        await add_read(snapshot=snapshot, scan=await add_scan(target=not_asked))

        counts = await repository.count_by_target(
            session=session, target_ids=[asked.id]
        )

        assert counts == {}

    async def test_empty_target_ids(
        self, session: AsyncSession, repository: ProductRepository
    ) -> None:
        assert await repository.count_by_target(session=session, target_ids=[]) == {}
