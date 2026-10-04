from sqlalchemy import String, column, select, table
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession

from src.db import run_migrations

REVISION_QUERY = select(column("version_num", String)).select_from(
    table("alembic_version")
)


class TestRunMigrations:
    async def test_test_database_is_at_head(
        self, session: AsyncSession, head_revision: str
    ) -> None:
        assert await session.scalar(REVISION_QUERY) == head_revision

    async def test_running_again_is_a_no_op(
        self, engine: AsyncEngine, head_revision: str
    ) -> None:
        await run_migrations(engine=engine)

        async with engine.connect() as connection:
            revisions = (await connection.scalars(REVISION_QUERY)).all()
        assert revisions == [head_revision]
