"""Boot the real application against the fake Discord server and its own database."""

from collections.abc import AsyncGenerator
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from scenarios.harness.app import (
    drop_scenario_database,
    recreate_scenario_database,
    require_scenario_settings,
    send_discord_requests_to,
    wait_for_scan_queue,
)
from scenarios.harness.errors import ScenarioHarnessError
from scenarios.harness.fake_sslv import FakeSslvSite
from scenarios.harness.ids import GUILD_ID
from scenarios.harness.legacy.driver import DiscordDriver
from scenarios.harness.legacy.fake_discord import FakeDiscordServer
from src.composition import build_app
from src.configs import Settings
from src.discord_bot import OverwatchBot


@dataclass(frozen=True, slots=True, kw_only=True)
class ScenarioApp:
    bot: OverwatchBot
    server: FakeDiscordServer
    sslv: FakeSslvSite
    settings: Settings
    session_factory: async_sessionmaker[AsyncSession]
    discord: DiscordDriver

    async def wait_for_scans_to_end(self) -> None:
        await wait_for_scan_queue()


@asynccontextmanager
async def run_scenario_app(*, settings: Settings) -> AsyncGenerator[ScenarioApp]:
    """Fresh database, fake Discord and ss.lv, real `build_app()` logged in; no gateway."""
    require_scenario_settings(settings=settings)
    async with AsyncExitStack() as teardown:
        await recreate_scenario_database(settings=settings)
        teardown.push_async_callback(drop_scenario_database, settings=settings)

        server = FakeDiscordServer()
        await server.start()
        teardown.push_async_callback(server.stop)

        send_discord_requests_to(base_url=server.base_url, teardown=teardown)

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
            discord=DiscordDriver(bot=bot, server=server, guild_id=GUILD_ID),
        )

        if server.unknown_requests:
            routes = ", ".join(
                f"{request.method} {request.path}"
                for request in server.unknown_requests
            )
            raise ScenarioHarnessError(f"bot called unknown Discord routes: {routes}")
