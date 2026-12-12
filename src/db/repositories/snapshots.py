"""Product snapshots: inserted, read, never changed."""

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.models import Read, Scan, Snapshot, StoredProduct
from src.db.repositories.base import BaseRepository


class SnapshotRepository(BaseRepository[Snapshot]):
    _model = Snapshot

    async def get_latest(
        self, *, session: AsyncSession, product_id: int
    ) -> Snapshot | None:
        statement = (
            select(Snapshot)
            .where(Snapshot.product_id == product_id)
            .order_by(Snapshot.id.desc())
            .limit(1)
        )
        return await session.scalar(statement)

    async def list_latest_for_target(
        self, *, session: AsyncSession, target_id: int
    ) -> list[tuple[StoredProduct, Snapshot]]:
        """Every product the target's scans read, with its latest snapshot from any scan, by product id."""
        products_read = (
            select(Read.product_id)
            .join(Scan, Scan.id == Read.scan_id)
            .where(Scan.target_id == target_id)
        )
        statement = (
            select(StoredProduct, Snapshot)
            .join(Snapshot, Snapshot.product_id == StoredProduct.id)
            .where(StoredProduct.id.in_(products_read))
            .ext(distinct_on(StoredProduct.id))
            .order_by(StoredProduct.id, Snapshot.id.desc())
        )
        rows = (await session.execute(statement)).all()
        return [(product, snapshot) for product, snapshot in rows]
