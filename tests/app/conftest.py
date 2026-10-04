"""Service-test fixtures: services wired to the per-test transactional session factory."""

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.app import StatusService


@pytest.fixture
def status_service(session_factory: async_sessionmaker[AsyncSession]) -> StatusService:
    """StatusService on the test database, inside the test's rolled-back transaction."""
    return StatusService(session_factory=session_factory)
