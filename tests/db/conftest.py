import pytest

from src.db import ProductRepository


@pytest.fixture
def product_repository() -> ProductRepository:
    return ProductRepository()
