"""Stored products, one per ad of a source."""

from collections.abc import Sequence
from typing import cast

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.models import Read, Scan, StoredProduct
from src.db.repositories.base import BaseRepository


class ProductRepository(BaseRepository[StoredProduct]):
    _model = StoredProduct

    async def get_by_source_id(
        self, *, session: AsyncSession, source: str, source_id: str
    ) -> StoredProduct | None:
        statement = select(StoredProduct).where(
            StoredProduct.source == source, StoredProduct.source_id == source_id
        )
        return await session.scalar(statement)

    async def count_by_target(
        self, *, session: AsyncSession, target_ids: Sequence[int]
    ) -> dict[int, int]:
        """Distinct products with a read from any scan of each target; a target without reads is absent."""
        statement = (
            select(Scan.target_id, func.count(func.distinct(Read.product_id)))
            .join(Scan, Scan.id == Read.scan_id)
            .where(Scan.target_id.in_(target_ids))
            .group_by(Scan.target_id)
        )
        rows = (await session.execute(statement)).all()
        # The IN filter leaves no scan without a target.
        return dict(cast(Sequence[tuple[int, int]], rows))
