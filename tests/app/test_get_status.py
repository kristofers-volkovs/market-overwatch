from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from src.app import StatusReport, StatusService
from src.configs import Settings

UNREACHABLE_PORT = 1


class TestGetStatus:
    async def test_reports_reachable_database_and_head_revision(
        self, status_service: StatusService, head_revision: str
    ) -> None:
        report = await status_service.get_status()

        assert report == StatusReport(
            database_ok=True, migration_revision=head_revision
        )

    async def test_reports_unreachable_database_without_raising(
        self, settings: Settings
    ) -> None:
        unreachable = settings.model_copy(
            update={"POSTGRES_HOST": "127.0.0.1", "POSTGRES_PORT": UNREACHABLE_PORT}
        )
        engine = create_async_engine(unreachable.database_url(), poolclass=NullPool)
        try:
            service = StatusService(session_factory=async_sessionmaker(engine))
            report = await service.get_status()
        finally:
            await engine.dispose()

        assert report == StatusReport(database_ok=False, migration_revision=None)
