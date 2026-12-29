from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlalchemy import Connection, String, column, select, table, text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine

from src.app.scan_label import ScanLabel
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

QUEUED_SCRAPE_WITH_AN_ERROR = """
WITH scan AS (
    INSERT INTO scans (label, kind, status, stats)
    VALUES ('{}', 'manual', 'interrupted', '{"pages_read": 1, "error_count": 1}') RETURNING id
)
INSERT INTO errors (id, scan_id, error_type, message, stack_trace, created_at)
SELECT gen_random_uuid(), id, 'ValueError', '', '', now() FROM scan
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

    async def test_a_scan_of_no_target_survives_a_downgrade_and_an_upgrade(
        self, connection: AsyncConnection
    ) -> None:
        def migrate(synchronous_connection: Connection) -> None:
            config = build_alembic_config(synchronous_connection)
            synchronous_connection.execute(text(QUEUED_SCRAPE_WITH_AN_ERROR))
            command.downgrade(config, "0002")
            command.upgrade(config, "0003")

        await connection.run_sync(migrate)

        [(kind, stats, started_at, label)] = await connection.execute(
            text("SELECT kind, stats, started_at, label FROM scans")
        )
        # Its errors are gone with their table, so none is counted.
        assert (kind, stats) == ("manual", {"pages_read": 1})
        assert started_at is not None
        # What was scanned is lost, but the history can show the scan.
        assert ScanLabel.model_validate(label).target_url == "https://www.ss.lv/lv/"
