"""Boot the real application against the fake Discord server and its own database."""

import asyncio
from collections.abc import AsyncGenerator
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass

import discord.http
import discord.webhook.async_
import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncConnection,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from src.app import SCRAPE_TASK_NAME
from src.composition import build_app
from src.configs import Settings
from src.discord_bot import OverwatchBot
from tests.scenarios.harness.driver import DiscordDriver
from tests.scenarios.harness.errors import ScenarioHarnessError
from tests.scenarios.harness.fake_discord import FakeDiscordServer
from tests.scenarios.harness.fake_sslv import FakeSslvSite
from tests.scenarios.harness.ids import SCENARIO_DATABASE_NAME

MAINTENANCE_DATABASE_NAME = "postgres"
DROP_SCENARIO_DATABASE = (
    f'DROP DATABASE IF EXISTS "{SCENARIO_DATABASE_NAME}" WITH (FORCE)'
)
CREATE_SCENARIO_DATABASE = f'CREATE DATABASE "{SCENARIO_DATABASE_NAME}"'
SCRAPE_END_TIMEOUT_SECONDS = 5.0


@dataclass(frozen=True, slots=True, kw_only=True)
class ScenarioApp:
    bot: OverwatchBot
    server: FakeDiscordServer
    sslv: FakeSslvSite
    settings: Settings
    session_factory: async_sessionmaker[AsyncSession]
    discord: DiscordDriver

    async def wait_for_scrape_to_end(self) -> None:
        """Wait until the background scrape task has returned.

        The fake records the CSV message before the bot has read Discord's answer,
        so the scrape still runs for a few loop turns after the message arrives.
        A person never types the next /scrape that fast; a scenario would.
        """
        scrape_tasks = [
            task for task in asyncio.all_tasks() if task.get_name() == SCRAPE_TASK_NAME
        ]
        if not scrape_tasks:
            return
        _, still_running = await asyncio.wait(
            scrape_tasks, timeout=SCRAPE_END_TIMEOUT_SECONDS
        )
        if still_running:
            raise ScenarioHarnessError(
                f"the scrape did not end within {SCRAPE_END_TIMEOUT_SECONDS} seconds"
            )


@asynccontextmanager
async def maintenance_connection(
    *, settings: Settings
) -> AsyncGenerator[AsyncConnection]:
    """A connection to the `postgres` database, for statements about other databases."""
    maintenance_engine = create_async_engine(
        settings.database_url(database=MAINTENANCE_DATABASE_NAME),
        # CREATE/DROP DATABASE cannot run inside a transaction.
        isolation_level="AUTOCOMMIT",
        poolclass=NullPool,
    )
    try:
        async with maintenance_engine.connect() as maintenance:
            yield maintenance
    finally:
        await maintenance_engine.dispose()


async def recreate_scenario_database(*, settings: Settings) -> None:
    try:
        async with maintenance_connection(settings=settings) as maintenance:
            await maintenance.execute(text(DROP_SCENARIO_DATABASE))
            await maintenance.execute(text(CREATE_SCENARIO_DATABASE))
    except Exception as exc:
        pytest.fail(
            f"Cannot prepare scenario database {SCENARIO_DATABASE_NAME!r} on "
            f"{settings.POSTGRES_HOST}:{settings.POSTGRES_PORT}: "
            f"{type(exc).__name__}: {exc}\n"
            "Is PostgreSQL running? Start it with `make run-db` "
            "(`make scenarios` does this for you). Check POSTGRES_* in .env.",
            pytrace=False,
        )


async def drop_scenario_database(*, settings: Settings) -> None:
    async with maintenance_connection(settings=settings) as maintenance:
        await maintenance.execute(text(DROP_SCENARIO_DATABASE))


async def scenario_database_exists(*, settings: Settings) -> bool:
    async with maintenance_connection(settings=settings) as maintenance:
        found = await maintenance.scalar(
            text("SELECT 1 FROM pg_database WHERE datname = :name"),
            {"name": SCENARIO_DATABASE_NAME},
        )
    return found is not None


@asynccontextmanager
async def run_scenario_app(*, settings: Settings) -> AsyncGenerator[ScenarioApp]:
    """Fresh database, fake Discord and ss.lv, real `build_app()` logged in; no gateway."""
    if settings.POSTGRES_DB != SCENARIO_DATABASE_NAME:
        raise ScenarioHarnessError(
            f"scenario settings must use database {SCENARIO_DATABASE_NAME!r}, "
            f"not {settings.POSTGRES_DB!r}"
        )
    guild_id = settings.DISCORD_GUILD_ID
    if guild_id is None:
        raise ScenarioHarnessError("scenario settings must set DISCORD_GUILD_ID")
    async with AsyncExitStack() as teardown:
        await recreate_scenario_database(settings=settings)
        teardown.push_async_callback(drop_scenario_database, settings=settings)

        server = FakeDiscordServer()
        await server.start()
        teardown.push_async_callback(server.stop)

        # Patching BASE reaches interaction replies only while webhooks share this Route.
        # Read through vars(): Route is imported there but not in the module's __all__.
        if vars(discord.webhook.async_)["Route"] is not discord.http.Route:
            raise ScenarioHarnessError(
                "discord.webhook.async_.Route is not discord.http.Route: "
                "interaction replies would bypass the fake Discord server"
            )
        real_base = discord.http.Route.BASE
        discord.http.Route.BASE = server.base_url

        def restore_discord_route() -> None:
            discord.http.Route.BASE = real_base

        teardown.callback(restore_discord_route)

        sslv = FakeSslvSite()
        application = await teardown.enter_async_context(
            build_app(settings=settings, sslv_transport=sslv.transport)
        )
        bot = await teardown.enter_async_context(application.bot)
        await bot.login(settings.DISCORD_BOT_TOKEN.get_secret_value())

        engine = create_async_engine(settings.database_url(), poolclass=NullPool)
        teardown.push_async_callback(engine.dispose)

        yield ScenarioApp(
            bot=bot,
            server=server,
            sslv=sslv,
            settings=settings,
            session_factory=async_sessionmaker(engine, expire_on_commit=False),
            discord=DiscordDriver(bot=bot, server=server, guild_id=guild_id),
        )

        if server.unknown_requests:
            routes = ", ".join(
                f"{request.method} {request.path}"
                for request in server.unknown_requests
            )
            raise ScenarioHarnessError(f"bot called unknown Discord routes: {routes}")
