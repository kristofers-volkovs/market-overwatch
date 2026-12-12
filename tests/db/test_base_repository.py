import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from src.db import ProductRepository, StoredProduct
from tests.conftest import FIXED_NOW, AddStoredProduct


@pytest.fixture
def product_repository() -> ProductRepository:
    return ProductRepository()


class TestBaseRepository:
    async def test_add_flushes(
        self, session: AsyncSession, product_repository: ProductRepository
    ) -> None:
        product = StoredProduct(
            source="sslv",
            source_id="new1",
            url="https://www.ss.lv/msg/lv/electronics/new1.html",
            category_path="electronics",
            first_seen_at=FIXED_NOW,
        )

        added = await product_repository.add(session=session, instance=product)

        assert added is product
        assert product.id is not None

    async def test_get_by_id_misses_an_unknown_id(
        self,
        session: AsyncSession,
        product_repository: ProductRepository,
        add_stored_product: AddStoredProduct,
    ) -> None:
        product = await add_stored_product()

        found = await product_repository.get_by_id(session=session, row_id=product.id)
        missing = await product_repository.get_by_id(
            session=session, row_id=product.id + 1
        )

        assert found is product
        assert missing is None
