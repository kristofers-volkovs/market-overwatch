import asyncio

import aiohttp
import discord
import discord.http
import pytest
from pytest_mock import MockerFixture
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from src.app import StatusReport, StatusService
from src.configs import Settings
from src.discord_bot import OverwatchBot
from tests.scenarios.harness import driver, step
from tests.scenarios.harness.app import (
    MAINTENANCE_DATABASE_NAME,
    ScenarioApp,
    run_scenario_app,
)
from tests.scenarios.harness.errors import ScenarioHarnessError
from tests.scenarios.harness.fake_discord import FakeDiscordServer
from tests.scenarios.harness.ids import GUILD_ID, SCENARIO_DATABASE_NAME

pytestmark = pytest.mark.scenario

REAL_DISCORD_BASE = "https://discord.com/api/v10"
# Fixed, not the patched driver constant: the late reply needs real I/O.
LATE_REPLY_TIMEOUT_SECONDS = 5.0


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
            assert app.server.base_url.startswith("http://127.0.0.1:")
        assert discord.http.Route.BASE == REAL_DISCORD_BASE

    async def test_cleans_up_when_scenario_body_raises(
        self, settings: Settings, scenario_settings: Settings
    ) -> None:
        with pytest.raises(RuntimeError, match="boom"):
            async with run_scenario_app(settings=scenario_settings):
                raise RuntimeError("boom")
        assert discord.http.Route.BASE == REAL_DISCORD_BASE
        assert not await scenario_database_exists(settings=settings)

    async def test_cleans_up_when_boot_raises(
        self, settings: Settings, scenario_settings: Settings, mocker: MockerFixture
    ) -> None:
        mocker.patch.object(
            OverwatchBot, "setup_hook", side_effect=RuntimeError("boot boom")
        )
        with pytest.raises(RuntimeError, match="boot boom"):
            async with run_scenario_app(settings=scenario_settings):
                pass
        assert discord.http.Route.BASE == REAL_DISCORD_BASE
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


class TestFakeDiscordServer:
    async def test_records_empty_json_body_on_unknown_route(self) -> None:
        server = FakeDiscordServer()
        await server.start()
        try:
            async with (
                aiohttp.ClientSession() as client,
                client.post(
                    f"{server.base_url}/scenario/empty",
                    data=b"",
                    headers={"content-type": "application/json"},
                ) as response,
            ):
                assert response.status == 404
            [recorded] = server.unknown_requests
            assert recorded.path == "/api/v10/scenario/empty"
            assert recorded.body is None
        finally:
            await server.stop()


class TestInvoke:
    async def test_returns_the_recorded_reply(self, app: ScenarioApp) -> None:
        reply = await app.discord.invoke("ping")
        assert reply.type == 4
        assert reply.ephemeral is True
        assert reply.content is not None and reply.content.startswith("Pong!")
        assert reply.payload["data"]["content"] == reply.content

    async def test_unknown_command_lists_synced_names(self, app: ScenarioApp) -> None:
        with pytest.raises(ScenarioHarnessError, match=r"'nope'.*ping"):
            await app.discord.invoke("nope")

    async def test_command_that_raises_reports_the_error(
        self, app: ScenarioApp, mocker: MockerFixture
    ) -> None:
        mocker.patch.object(
            StatusService, "get_status", side_effect=RuntimeError("boom")
        )
        with pytest.raises(ScenarioHarnessError, match=r"ping.*RuntimeError.*boom"):
            await app.discord.invoke("ping")

    async def test_missing_reply_times_out_with_a_hint(
        self,
        app: ScenarioApp,
        mocker: MockerFixture,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(driver, "REPLY_TIMEOUT_SECONDS", 0.05)
        release = asyncio.Event()

        async def hang() -> StatusReport:
            await release.wait()
            return StatusReport(database_ok=True, migration_revision=None)

        mocker.patch.object(StatusService, "get_status", side_effect=hang)
        with pytest.raises(
            ScenarioHarnessError,
            match=r"/ping sent no reply within 0\.05 seconds.*outside the command tree",
        ):
            await app.discord.invoke("ping")
        # Let the command finish so no task is left pending at teardown.
        release.set()
        async with asyncio.timeout(LATE_REPLY_TIMEOUT_SECONDS):
            # First id holds because `app` is function-scoped: fresh driver per test.
            await app.server.wait_for_callback(
                interaction_id=driver.FIRST_INTERACTION_ID
            )

    async def test_registered_commands_expose_the_sync(self, app: ScenarioApp) -> None:
        assert [c["name"] for c in app.discord.registered_commands] == ["ping"]


class TestStep:
    def test_failure_carries_the_step_title(self) -> None:
        with pytest.raises(AssertionError) as raised, step("2. /ping replies"):
            raise AssertionError("wrong content")
        assert "scenario step failed: 2. /ping replies" in raised.value.__notes__

    def test_passing_step_is_silent(self) -> None:
        with step("1. boot"):
            pass
