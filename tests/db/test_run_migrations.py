from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import String, column, select, table
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from src.db import run_migrations
from src.db.models import Base

REVISION_QUERY = select(column("version_num", String)).select_from(
    table("alembic_version")
)


class TestRunMigrations:
    async def test_running_again_is_a_no_op(
        self, engine: AsyncEngine, head_revision: str
    ) -> None:
        await run_migrations(engine=engine)

        async with engine.connect() as connection:
            revisions = (await connection.scalars(REVISION_QUERY)).all()
        assert revisions == [head_revision]

    async def test_migrations_match_the_models(
        self, connection: AsyncConnection
    ) -> None:
        differences = await connection.run_sync(
            lambda synchronous_connection: compare_metadata(
                MigrationContext.configure(synchronous_connection), Base.metadata
            )
        )

        assert differences == []
