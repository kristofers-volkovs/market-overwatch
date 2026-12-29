from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import Connection, String, column, select, table, text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from src.db import run_migrations
from src.db.migrate import build_alembic_config
from src.db.models import Base

REVISION_QUERY = select(column("version_num", String)).select_from(
    table("alembic_version")
)

TARGET_AND_SCAN_AT_0002 = """
WITH target AS (
    INSERT INTO overwatch_targets (
        source, category_path, display_url, search, filters, payload, created_at,
        is_deleted
    ) VALUES (
        'sslv', 'a/b', 'https://www.ss.lv/a/b/', '',
        '[{"label": "Cena", "display": "max 300"},
          {"label": "Stāv.", "display": "lietota"}]',
        '{}', now(), false
    ) RETURNING id
)
INSERT INTO scans (target_id, kind, status, stats, started_at)
SELECT id, 'deep', 'finished', '{}', now() FROM target
"""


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

    async def test_scans_from_before_the_labels_are_named_by_their_target(
        self, connection: AsyncConnection
    ) -> None:
        def migrate(synchronous_connection: Connection) -> None:
            config = build_alembic_config(synchronous_connection)
            command.downgrade(config, "0002")
            synchronous_connection.execute(text(TARGET_AND_SCAN_AT_0002))
            command.upgrade(config, "0003")
            # The older schema has no place for a scan of no target.
            synchronous_connection.execute(
                text(
                    "INSERT INTO scans (label, kind, status, stats) "
                    "VALUES ('{}', 'manual', 'interrupted', '{}')"
                )
            )
            command.downgrade(config, "0002")
            command.upgrade(config, "0003")

        await connection.run_sync(migrate)

        labels = (await connection.scalars(text("SELECT label FROM scans"))).all()
        assert labels == [
            {
                "source": "sslv",
                "category_path": "a/b",
                "target_url": "https://www.ss.lv/a/b/",
                "search": "",
                "filter_lines": ["Cena: max 300", "Stāv.: lietota"],
            }
        ]
