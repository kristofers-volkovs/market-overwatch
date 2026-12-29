"""Reads: one product seen by one scan."""

from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.db.models import Read
from src.db.repositories.base import BaseRepository


class ReadRepository(BaseRepository[Read]):
    _model = Read

    async def last_read_at(
        self, *, session: AsyncSession, product_id: int
    ) -> datetime | None:
        """When any scan last saw the product in a list; None when none did."""
        statement = select(func.max(Read.read_at)).where(Read.product_id == product_id)
        return await session.scalar(statement)
