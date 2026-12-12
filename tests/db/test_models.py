from decimal import Decimal

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.db import Snapshot
from tests.conftest import AddStoredProduct, AddStoredSnapshot


class TestModels:
    async def test_product_is_unique_by_source_and_source_id(
        self, add_stored_product: AddStoredProduct
    ) -> None:
        await add_stored_product(source="sslv", source_id="abc123")
        await add_stored_product(source="other", source_id="abc123")

        with pytest.raises(IntegrityError):
            await add_stored_product(source="sslv", source_id="abc123")

    @pytest.mark.parametrize(
        "price", [Decimal("326830"), Decimal("99.5"), Decimal("100.00")]
    )
    async def test_price_keeps_its_text(
        self,
        session: AsyncSession,
        session_factory: async_sessionmaker[AsyncSession],
        add_stored_product: AddStoredProduct,
        add_stored_snapshot: AddStoredSnapshot,
        price: Decimal,
    ) -> None:
        snapshot = await add_stored_snapshot(
            product=await add_stored_product(), price=price
        )
        await session.commit()

        async with session_factory() as reader:
            stored_price = await reader.scalar(
                select(Snapshot.price).where(Snapshot.id == snapshot.id)
            )

        assert str(stored_price) == str(price)
