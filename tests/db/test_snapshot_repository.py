from decimal import Decimal

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from src.db import SnapshotRepository
from src.db.repositories.protocols import SnapshotRepositoryProtocol
from tests.db.conftest import AddProduct, AddRead, AddScan, AddSnapshot, AddTarget

SNAPSHOT_METHODS = {"add", "get_by_id", "get_latest", "list_latest_for_target"}


@pytest.fixture
def repository() -> SnapshotRepository:
    return SnapshotRepository()


def public_methods(cls: type) -> set[str]:
    return {
        name
        for name in dir(cls)
        if not name.startswith("_") and callable(getattr(cls, name))
    }


def test_no_repository_changes_a_snapshot() -> None:
    assert public_methods(SnapshotRepository) == SNAPSHOT_METHODS
    assert public_methods(SnapshotRepositoryProtocol) == SNAPSHOT_METHODS


class TestGetLatest:
    async def test_none_without_snapshots(
        self,
        session: AsyncSession,
        repository: SnapshotRepository,
        add_product: AddProduct,
    ) -> None:
        product = await add_product()

        assert (
            await repository.get_latest(session=session, product_id=product.id) is None
        )

    async def test_the_only_snapshot(
        self,
        session: AsyncSession,
        repository: SnapshotRepository,
        add_product: AddProduct,
        add_snapshot: AddSnapshot,
    ) -> None:
        product = await add_product()
        snapshot = await add_snapshot(product=product)

        latest = await repository.get_latest(session=session, product_id=product.id)

        assert latest is snapshot

    async def test_highest_id_of_three(
        self,
        session: AsyncSession,
        repository: SnapshotRepository,
        add_product: AddProduct,
        add_snapshot: AddSnapshot,
    ) -> None:
        product = await add_product()
        other_product = await add_product(source_id="other")
        await add_snapshot(product=product, price=Decimal("300"))
        await add_snapshot(product=product, price=Decimal("280"))
        newest = await add_snapshot(product=product, price=Decimal("250"))
        await add_snapshot(product=other_product)

        latest = await repository.get_latest(session=session, product_id=product.id)

        assert latest is newest


class TestListLatestForTarget:
    async def test_latest_snapshot_of_each_product_the_target_read(
        self,
        session: AsyncSession,
        repository: SnapshotRepository,
        add_target: AddTarget,
        add_product: AddProduct,
        add_snapshot: AddSnapshot,
        add_scan: AddScan,
        add_read: AddRead,
    ) -> None:
        target = await add_target()
        other_target = await add_target()
        target_scan = await add_scan(target=target)
        other_scan = await add_scan(target=other_target)
        shared = await add_product(source_id="shared")
        own = await add_product(source_id="own")
        only_other = await add_product(source_id="only-other")
        own_snapshot = await add_snapshot(product=own)
        await add_read(snapshot=own_snapshot, scan=target_scan)
        first_shared_snapshot = await add_snapshot(product=shared, price=Decimal("300"))
        await add_read(snapshot=first_shared_snapshot, scan=target_scan)
        newer_shared_snapshot = await add_snapshot(product=shared, price=Decimal("250"))
        await add_read(snapshot=newer_shared_snapshot, scan=other_scan)
        await add_read(snapshot=await add_snapshot(product=only_other), scan=other_scan)

        rows = await repository.list_latest_for_target(
            session=session, target_id=target.id
        )

        assert rows == [(shared, newer_shared_snapshot), (own, own_snapshot)]

    async def test_unknown_target(
        self,
        session: AsyncSession,
        repository: SnapshotRepository,
        add_target: AddTarget,
        add_product: AddProduct,
        add_snapshot: AddSnapshot,
        add_scan: AddScan,
        add_read: AddRead,
    ) -> None:
        target = await add_target()
        snapshot = await add_snapshot(product=await add_product())
        await add_read(snapshot=snapshot, scan=await add_scan(target=target))

        rows = await repository.list_latest_for_target(
            session=session, target_id=target.id + 1
        )

        assert rows == []
