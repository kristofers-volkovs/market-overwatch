from decimal import Decimal

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from src.db import SnapshotRepository
from src.db.repositories.protocols import SnapshotRepositoryProtocol
from tests.conftest import (
    AddStoredProduct,
    AddStoredRead,
    AddStoredScan,
    AddStoredSnapshot,
    AddStoredTarget,
)

SNAPSHOT_METHODS = {"add", "get_by_id", "get_latest", "list_latest_for_target"}


@pytest.fixture
def snapshot_repository() -> SnapshotRepository:
    return SnapshotRepository()


def public_methods(inspected_class: type) -> set[str]:
    return {
        name
        for name in dir(inspected_class)
        if not name.startswith("_") and callable(getattr(inspected_class, name))
    }


def test_snapshot_repository_has_no_method_that_changes_a_snapshot() -> None:
    assert public_methods(SnapshotRepository) == SNAPSHOT_METHODS
    assert public_methods(SnapshotRepositoryProtocol) == SNAPSHOT_METHODS


class TestGetLatest:
    async def test_none_without_snapshots(
        self,
        session: AsyncSession,
        snapshot_repository: SnapshotRepository,
        add_stored_product: AddStoredProduct,
    ) -> None:
        product = await add_stored_product()

        assert (
            await snapshot_repository.get_latest(session=session, product_id=product.id)
            is None
        )

    async def test_highest_id_of_three(
        self,
        session: AsyncSession,
        snapshot_repository: SnapshotRepository,
        add_stored_product: AddStoredProduct,
        add_stored_snapshot: AddStoredSnapshot,
    ) -> None:
        product = await add_stored_product()
        other_product = await add_stored_product(source_id="other")
        await add_stored_snapshot(product=product, price=Decimal("300"))
        await add_stored_snapshot(product=product, price=Decimal("280"))
        newest = await add_stored_snapshot(product=product, price=Decimal("250"))
        await add_stored_snapshot(product=other_product)

        latest = await snapshot_repository.get_latest(
            session=session, product_id=product.id
        )

        assert latest is newest


class TestListLatestForTarget:
    async def test_latest_snapshot_of_each_product_the_target_read(
        self,
        session: AsyncSession,
        snapshot_repository: SnapshotRepository,
        add_stored_target: AddStoredTarget,
        add_stored_product: AddStoredProduct,
        add_stored_snapshot: AddStoredSnapshot,
        add_stored_scan: AddStoredScan,
        add_stored_read: AddStoredRead,
    ) -> None:
        target = await add_stored_target()
        other_target = await add_stored_target()
        target_scan = await add_stored_scan(target=target)
        other_scan = await add_stored_scan(target=other_target)
        shared = await add_stored_product(source_id="shared")
        own = await add_stored_product(source_id="own")
        only_other = await add_stored_product(source_id="only-other")
        own_snapshot = await add_stored_snapshot(product=own)
        await add_stored_read(snapshot=own_snapshot, scan=target_scan)
        first_shared_snapshot = await add_stored_snapshot(
            product=shared, price=Decimal("300")
        )
        await add_stored_read(snapshot=first_shared_snapshot, scan=target_scan)
        newer_shared_snapshot = await add_stored_snapshot(
            product=shared, price=Decimal("250")
        )
        await add_stored_read(snapshot=newer_shared_snapshot, scan=other_scan)
        await add_stored_read(
            snapshot=await add_stored_snapshot(product=only_other), scan=other_scan
        )

        rows = await snapshot_repository.list_latest_for_target(
            session=session, target_id=target.id
        )

        assert rows == [(shared, newer_shared_snapshot), (own, own_snapshot)]
