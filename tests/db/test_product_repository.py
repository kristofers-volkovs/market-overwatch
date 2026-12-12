import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from src.db import ProductRepository
from tests.conftest import (
    AddStoredProduct,
    AddStoredRead,
    AddStoredScan,
    AddStoredSnapshot,
    AddStoredTarget,
)


@pytest.fixture
def product_repository() -> ProductRepository:
    return ProductRepository()


class TestGetBySourceId:
    async def test_misses_an_unknown_id(
        self,
        session: AsyncSession,
        product_repository: ProductRepository,
        add_stored_product: AddStoredProduct,
    ) -> None:
        await add_stored_product(source="sslv", source_id="abc123")

        found = await product_repository.get_by_source_id(
            session=session, source="sslv", source_id="xyz789"
        )

        assert found is None

    async def test_keeps_sources_apart(
        self,
        session: AsyncSession,
        product_repository: ProductRepository,
        add_stored_product: AddStoredProduct,
    ) -> None:
        await add_stored_product(source="sslv", source_id="abc123")
        other = await add_stored_product(source="other", source_id="abc123")

        found = await product_repository.get_by_source_id(
            session=session, source="other", source_id="abc123"
        )
        missing = await product_repository.get_by_source_id(
            session=session, source="third", source_id="abc123"
        )

        assert found is other
        assert missing is None


class TestCountByTarget:
    async def test_counts_distinct_products_per_target(
        self,
        session: AsyncSession,
        product_repository: ProductRepository,
        add_stored_target: AddStoredTarget,
        add_stored_product: AddStoredProduct,
        add_stored_snapshot: AddStoredSnapshot,
        add_stored_scan: AddStoredScan,
        add_stored_read: AddStoredRead,
    ) -> None:
        first_target = await add_stored_target()
        second_target = await add_stored_target()
        silent_target = await add_stored_target()
        shared = await add_stored_snapshot(
            product=await add_stored_product(source_id="shared")
        )
        only_first = await add_stored_snapshot(
            product=await add_stored_product(source_id="first")
        )
        first_scan = await add_stored_scan(target=first_target)
        later_first_scan = await add_stored_scan(target=first_target)
        second_scan = await add_stored_scan(target=second_target)
        await add_stored_read(snapshot=shared, scan=first_scan)
        await add_stored_read(snapshot=shared, scan=later_first_scan)
        await add_stored_read(snapshot=only_first, scan=first_scan)
        await add_stored_read(snapshot=shared, scan=second_scan)

        counts = await product_repository.count_by_target(
            session=session,
            target_ids=[first_target.id, second_target.id, silent_target.id],
        )

        assert counts == {first_target.id: 2, second_target.id: 1}

    async def test_leaves_out_targets_not_asked_for(
        self,
        session: AsyncSession,
        product_repository: ProductRepository,
        add_stored_target: AddStoredTarget,
        add_stored_product: AddStoredProduct,
        add_stored_snapshot: AddStoredSnapshot,
        add_stored_scan: AddStoredScan,
        add_stored_read: AddStoredRead,
    ) -> None:
        asked = await add_stored_target()
        not_asked = await add_stored_target()
        snapshot = await add_stored_snapshot(product=await add_stored_product())
        await add_stored_read(
            snapshot=snapshot, scan=await add_stored_scan(target=not_asked)
        )

        counts = await product_repository.count_by_target(
            session=session, target_ids=[asked.id]
        )

        assert counts == {}

    async def test_no_target_ids_gives_no_counts(
        self, session: AsyncSession, product_repository: ProductRepository
    ) -> None:
        assert (
            await product_repository.count_by_target(session=session, target_ids=[])
            == {}
        )
