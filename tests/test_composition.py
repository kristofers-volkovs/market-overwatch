from sqlalchemy import text

from scenarios.harness.database import drop_database, recreate_database
from src.composition import build_app
from src.configs import Settings
from src.db import build_engine, run_migrations

# One that stopped while it ran, one that still waited, one that had ended.
SCANS_LEFT_BEHIND = """
INSERT INTO scans (label, kind, status, stats, finished_at)
VALUES ('{}', 'deep', 'running', '{}', NULL),
       ('{}', 'deep', 'queued', '{}', NULL),
       ('{}', 'deep', 'finished', '{}', now())
"""


async def test_start_marks_the_scans_of_the_last_run_interrupted(
    settings: Settings,
) -> None:
    startup_settings = settings.model_copy(
        update={"POSTGRES_DB": "market_overwatch_startup_test"}
    )
    await recreate_database(settings=startup_settings)
    engine = build_engine(settings=startup_settings)
    try:
        await run_migrations(engine=engine)
        async with engine.begin() as connection:
            await connection.execute(text(SCANS_LEFT_BEHIND))

        async with build_app(settings=startup_settings), engine.connect() as connection:
            statuses = await connection.scalars(
                text("SELECT status FROM scans ORDER BY id")
            )
            assert list(statuses) == ["interrupted", "interrupted", "finished"]
    finally:
        await engine.dispose()
        await drop_database(settings=startup_settings)
