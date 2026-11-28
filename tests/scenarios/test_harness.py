import discord
import discord.http
import discord.webhook.async_
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from src.configs import Settings
from tests.scenarios.harness.app import (
    MAINTENANCE_DATABASE_NAME,
    ScenarioApp,
    run_scenario_app,
)
from tests.scenarios.harness.errors import ScenarioHarnessError
from tests.scenarios.harness.ids import GUILD_ID, SCENARIO_DATABASE_NAME

pytestmark = pytest.mark.scenario

REAL_DISCORD_BASE = "https://discord.com/api/v10"


async def create_leftover_scenario_database(
    *, settings: Settings, scenario_settings: Settings
) -> None:
    """A scenario database with a stray table, as a crashed earlier run might leave it."""
    maintenance_engine = create_async_engine(
        settings.database_url(database=MAINTENANCE_DATABASE_NAME),
        isolation_level="AUTOCOMMIT",
        poolclass=NullPool,
    )
    try:
        async with maintenance_engine.connect() as maintenance:
            await maintenance.execute(
                text(f'DROP DATABASE IF EXISTS "{SCENARIO_DATABASE_NAME}" WITH (FORCE)')
            )
            await maintenance.execute(
                text(f'CREATE DATABASE "{SCENARIO_DATABASE_NAME}"')
            )
    finally:
        await maintenance_engine.dispose()
    scenario_engine = create_async_engine(
        scenario_settings.database_url(), poolclass=NullPool
    )
    try:
        async with scenario_engine.begin() as scenario:
            await scenario.execute(text("CREATE TABLE leftover (id integer)"))
    finally:
        await scenario_engine.dispose()


async def scenario_database_exists(*, settings: Settings) -> bool:
    maintenance_engine = create_async_engine(
        settings.database_url(database=MAINTENANCE_DATABASE_NAME), poolclass=NullPool
    )
    try:
        async with maintenance_engine.connect() as maintenance:
            found = await maintenance.scalar(
                text("SELECT 1 FROM pg_database WHERE datname = :name"),
                {"name": SCENARIO_DATABASE_NAME},
            )
    finally:
        await maintenance_engine.dispose()
    return found is not None


class TestBoot:
    async def test_migrates_scenario_database(
        self, app: ScenarioApp, head_revision: str
    ) -> None:
        async with app.session_factory() as session:
            assert (
                await session.scalar(text("SELECT current_database()"))
                == SCENARIO_DATABASE_NAME
            )
            assert (
                await session.scalar(text("SELECT version_num FROM alembic_version"))
                == head_revision
            )

    async def test_syncs_commands_to_configured_guild(self, app: ScenarioApp) -> None:
        commands = app.server.synced_commands(guild_id=GUILD_ID)
        assert [command["name"] for command in commands] == ["ping"]
        assert all("id" in command for command in commands)

    async def test_no_unknown_routes_during_boot(self, app: ScenarioApp) -> None:
        assert app.server.unknown_requests == []

    async def test_starts_from_empty_database_when_one_was_left_behind(
        self, settings: Settings, scenario_settings: Settings
    ) -> None:
        await create_leftover_scenario_database(
            settings=settings, scenario_settings=scenario_settings
        )
        async with (
            run_scenario_app(settings=scenario_settings) as app,
            app.session_factory() as session,
        ):
            assert await session.scalar(text("SELECT to_regclass('leftover')")) is None


class TestIsolation:
    async def test_routes_point_at_fake_then_are_restored(
        self, scenario_settings: Settings
    ) -> None:
        async with run_scenario_app(settings=scenario_settings) as app:
            assert app.server.base_url == discord.http.Route.BASE
            assert app.server.base_url == discord.webhook.async_.Route.BASE
            assert app.server.base_url.startswith("http://127.0.0.1:")
        assert discord.http.Route.BASE == REAL_DISCORD_BASE
        assert discord.webhook.async_.Route.BASE == REAL_DISCORD_BASE

    async def test_cleans_up_when_scenario_body_raises(
        self, settings: Settings, scenario_settings: Settings
    ) -> None:
        with pytest.raises(RuntimeError, match="boom"):
            async with run_scenario_app(settings=scenario_settings):
                raise RuntimeError("boom")
        assert discord.http.Route.BASE == REAL_DISCORD_BASE
        assert discord.webhook.async_.Route.BASE == REAL_DISCORD_BASE
        assert not await scenario_database_exists(settings=settings)

    async def test_unknown_route_fails_the_scenario(
        self, scenario_settings: Settings
    ) -> None:
        with pytest.raises(
            ScenarioHarnessError, match=r"GET /api/v10/scenario/unknown"
        ):
            async with run_scenario_app(settings=scenario_settings) as app:
                with pytest.raises(discord.HTTPException):
                    await app.bot.http.request(
                        discord.http.Route("GET", "/scenario/unknown")
                    )
