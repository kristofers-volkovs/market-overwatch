"""Boot the real application against the fake Discord, the fake ss.lv and its own database."""

import asyncio
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import (
    AbstractAsyncContextManager,
    AsyncExitStack,
    asynccontextmanager,
)
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import discord
import discord.gateway
import discord.http
import discord.webhook.async_
import pytest
import yarl
from discord import app_commands
from discord.ui.view import BaseView
from playwright.async_api import Browser
from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncConnection,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from scenarios.harness.browser import open_local_page
from scenarios.harness.discord.owner import DiscordOwner
from scenarios.harness.discord.server import FakeDiscordServer
from scenarios.harness.errors import ScenarioHarnessError
from scenarios.harness.fake_sslv import FakeSslvSite
from scenarios.harness.ids import GUILD_ID, SCENARIO_DATABASE_NAME
from scenarios.harness.steps import ScenarioSteps, empty_directory, write_messages
from src.app import SCAN_QUEUE_TASK_NAME
from src.composition import build_app
from src.configs import Settings
from src.discord_bot import OverwatchBot

MAINTENANCE_DATABASE_NAME = "postgres"
DROP_SCENARIO_DATABASE = (
    f'DROP DATABASE IF EXISTS "{SCENARIO_DATABASE_NAME}" WITH (FORCE)'
)
CREATE_SCENARIO_DATABASE = f'CREATE DATABASE "{SCENARIO_DATABASE_NAME}"'
SCANS_END_TIMEOUT_SECONDS = 5.0
CONNECT_TIMEOUT_SECONDS = 10.0
HANDLERS_END_TIMEOUT_SECONDS = 5.0
# How discord.py 2.7.1 names the tasks it handles interactions in.
HANDLER_TASK_NAMES = (
    "CommandTree-invoker",
    "discord-ui-view-dispatch-",
    "discord-ui-modal-dispatch-",
)
ON_ERROR = "on_error"  # of discord.py's views and modals
DISCORD_PACKAGE = str(Path(discord.__file__).parent)


@dataclass(frozen=True, slots=True, kw_only=True)
class BootedApp:
    bot: OverwatchBot
    server: FakeDiscordServer
    sslv: FakeSslvSite
    settings: Settings
    session_factory: async_sessionmaker[AsyncSession]
    command_errors: list[Exception]  # causes of errors from the command tree

    async def wait_for_scans_to_end(self) -> None:
        await wait_for_scan_queue()


@dataclass(frozen=True, slots=True, kw_only=True)
class ScenarioApp(BootedApp):
    """The booted application with the owner at the look-alike page."""

    discord: DiscordOwner
    steps: ScenarioSteps

    def step(self, title: str) -> AbstractAsyncContextManager[None]:
        """A named step; it ends with a screenshot, also when it fails."""
        return self.steps.step(title)


async def wait_for_scan_queue() -> None:
    """Wait until the scan queue's task has returned, past its last channel message."""
    queue_tasks = [
        task for task in asyncio.all_tasks() if task.get_name() == SCAN_QUEUE_TASK_NAME
    ]
    if not queue_tasks:
        return
    _, still_running = await asyncio.wait(
        queue_tasks, timeout=SCANS_END_TIMEOUT_SECONDS
    )
    if still_running:
        raise ScenarioHarnessError(
            f"the scans did not end within {SCANS_END_TIMEOUT_SECONDS} seconds"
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


def require_scenario_settings(*, settings: Settings) -> None:
    if settings.POSTGRES_DB != SCENARIO_DATABASE_NAME:
        raise ScenarioHarnessError(
            f"scenario settings must use database {SCENARIO_DATABASE_NAME!r}, "
            f"not {settings.POSTGRES_DB!r}"
        )
    if settings.DISCORD_GUILD_ID != GUILD_ID:
        raise ScenarioHarnessError(
            f"scenario settings must set DISCORD_GUILD_ID to {GUILD_ID}"
        )


def send_discord_requests_to(*, base_url: str, teardown: AsyncExitStack) -> None:
    """Patch discord.py's REST address until the teardown."""
    # Patching BASE reaches interaction replies only while webhooks share this Route.
    # Read through vars(): Route is imported there but not in the module's __all__.
    if vars(discord.webhook.async_)["Route"] is not discord.http.Route:
        raise ScenarioHarnessError(
            "discord.webhook.async_.Route is not discord.http.Route: "
            "interaction replies would bypass the fake Discord server"
        )
    real_base = discord.http.Route.BASE

    def restore() -> None:
        discord.http.Route.BASE = real_base

    teardown.callback(restore)
    discord.http.Route.BASE = base_url


def connect_discord_gateway_to(*, gateway_url: str, teardown: AsyncExitStack) -> None:
    """Patch discord.py's gateway address until the teardown."""
    real_gateway = discord.gateway.DiscordWebSocket.DEFAULT_GATEWAY

    def restore() -> None:
        discord.gateway.DiscordWebSocket.DEFAULT_GATEWAY = real_gateway

    teardown.callback(restore)
    discord.gateway.DiscordWebSocket.DEFAULT_GATEWAY = yarl.URL(gateway_url)


def record_command_errors(*, bot: OverwatchBot) -> list[Exception]:
    """The list every later error from the command tree is added to, by its cause."""
    causes: list[Exception] = []
    original_on_error = bot.tree.on_error

    async def record(
        interaction: discord.Interaction[OverwatchBot],
        error: app_commands.AppCommandError,
    ) -> None:
        causes.append(
            error.original
            if isinstance(error, app_commands.CommandInvokeError)
            else error
        )
        await original_on_error(interaction, error)

    bot.tree.error(record)
    return causes


def report_callback_errors(
    *, report_problem: Callable[[str], None], teardown: AsyncExitStack
) -> None:
    """Patch discord.py's `on_error` of views and modals until the teardown.

    By default it only logs what a button, select or modal callback raised. A view with
    an `on_error` of its own is left alone: there the bot deals with the error.
    """

    def reporting(log_error: Callable[..., Awaitable[None]]) -> Any:
        async def report_and_log(
            view: BaseView,
            interaction: discord.Interaction[Any],
            error: Exception,
            /,
            *item: discord.ui.Item[Any],
        ) -> None:
            # What Discord refused is a problem already.
            if not isinstance(error, discord.HTTPException):
                report_problem(
                    f"callback of {type(view).__name__}: {type(error).__name__}: {error}"
                )
            await log_error(view, interaction, error, *item)

        return report_and_log

    for view_class in (BaseView, discord.ui.Modal):
        real_on_error = view_class.on_error
        teardown.callback(setattr, view_class, ON_ERROR, real_on_error)
        setattr(view_class, ON_ERROR, reporting(real_on_error))


async def wait_until_connected(
    *, running: asyncio.Task[None], connected: asyncio.Event, timeout_seconds: float
) -> None:
    """Wait for the running bot to connect; raise what stopped it, if anything did."""
    connecting = asyncio.create_task(connected.wait())
    try:
        await asyncio.wait(
            {running, connecting},
            timeout=timeout_seconds,
            return_when=asyncio.FIRST_COMPLETED,
        )
    finally:
        connecting.cancel()
    require_running(running)
    if not connected.is_set():
        raise ScenarioHarnessError(
            "the bot did not connect to the fake gateway"
            f" within {timeout_seconds} seconds"
        )


def require_running(running: asyncio.Task[None]) -> None:
    if running.done():
        running.result()
        raise ScenarioHarnessError("the bot stopped on its own")


async def wait_for_handlers(*, timeout_seconds: float) -> None:
    """Wait until every interaction is handled; one that hangs is an error."""
    handlers = [
        task
        for task in asyncio.all_tasks()
        if task.get_name().startswith(HANDLER_TASK_NAMES)
    ]
    if not handlers:
        return
    _, still_running = await asyncio.wait(handlers, timeout=timeout_seconds)
    if still_running:
        names = ", ".join(sorted(task.get_name() for task in still_running))
        raise ScenarioHarnessError(
            f"the bot was still handling interactions after {timeout_seconds}"
            f" seconds: {names}"
        )


async def stop_bot(*, bot: OverwatchBot, running: asyncio.Task[None]) -> None:
    """Close the bot, connected or not, and end what discord.py left running."""
    # The wait before `on_ready` (2 seconds) and unfinished handlers outlive close().
    left_running = {
        task
        for task in asyncio.all_tasks()
        if task is not running and is_discord_task(task)
    }
    for task in left_running:
        task.cancel()
    await asyncio.gather(*left_running, return_exceptions=True)
    await bot.close()
    # A bot that never connected sleeps between attempts, closed or not.
    running.cancel()
    await asyncio.wait({running})


def own_error(running: asyncio.Task[None]) -> BaseException | None:
    """What ended the bot's task, when that was not the teardown."""
    if not running.done() or running.cancelled():
        return None
    return running.exception()


def is_discord_task(task: asyncio.Task[Any]) -> bool:
    code = getattr(task.get_coro(), "cr_code", None)
    return code is not None and code.co_filename.startswith(DISCORD_PACKAGE)


@asynccontextmanager
async def run_booted_app(
    *,
    settings: Settings,
    acknowledge_seconds: float = 3.0,
    connect_timeout_seconds: float = CONNECT_TIMEOUT_SECONDS,
    handlers_end_timeout_seconds: float = HANDLERS_END_TIMEOUT_SECONDS,
) -> AsyncGenerator[BootedApp]:
    """Fresh database, fake Discord and ss.lv, the real application connected.

    Raises at the end for an interaction handler that hangs, and for problems nobody
    expected: what the fake Discord met, and errors in callbacks.
    """
    require_scenario_settings(settings=settings)
    server = FakeDiscordServer(acknowledge_seconds=acknowledge_seconds)
    running: asyncio.Task[None] | None = None
    try:
        async with AsyncExitStack() as teardown:
            await recreate_scenario_database(settings=settings)
            teardown.push_async_callback(drop_scenario_database, settings=settings)

            await server.start()
            teardown.push_async_callback(server.stop)
            send_discord_requests_to(base_url=server.base_url, teardown=teardown)
            connect_discord_gateway_to(
                gateway_url=server.gateway_url, teardown=teardown
            )

            report_callback_errors(
                report_problem=server.report_problem, teardown=teardown
            )

            sslv = FakeSslvSite()
            application = await teardown.enter_async_context(
                build_app(settings=settings, sslv_transport=sslv.transport)
            )
            bot = await teardown.enter_async_context(application.bot)
            command_errors = record_command_errors(bot=bot)
            running = asyncio.create_task(
                bot.start(settings.DISCORD_BOT_TOKEN.get_secret_value())
            )
            teardown.push_async_callback(stop_bot, bot=bot, running=running)
            await wait_until_connected(
                running=running,
                connected=server.connected,
                timeout_seconds=connect_timeout_seconds,
            )

            engine = create_async_engine(settings.database_url())
            teardown.push_async_callback(engine.dispose)

            yield BootedApp(
                bot=bot,
                server=server,
                sslv=sslv,
                settings=settings,
                session_factory=async_sessionmaker(engine, expire_on_commit=False),
                command_errors=command_errors,
            )
            require_running(running)
            await wait_for_handlers(timeout_seconds=handlers_end_timeout_seconds)
    # pytest's own failures (pytest.fail, pytest.raises) are no Exception.
    except (Exception, pytest.fail.Exception) as exc:
        bot_error = None if running is None else own_error(running)
        if bot_error is not None and bot_error is not exc:
            exc.add_note(f"the bot stopped: {type(bot_error).__name__}: {bot_error}")
        for problem in server.unexpected_problems:
            exc.add_note(f"fake Discord: {problem}")
        raise
    if server.unexpected_problems:
        raise ScenarioHarnessError(
            "unexpected Discord problems:\n" + "\n".join(server.unexpected_problems)
        )


@asynccontextmanager
async def run_scenario_app(
    *,
    settings: Settings,
    browser: Browser,
    artifacts_directory: Path,
    acknowledge_seconds: float = 3.0,
) -> AsyncGenerator[ScenarioApp]:
    """The booted application, and its look-alike page open in the browser.

    The directory is emptied first; screenshots and the bot's messages are left in it.
    """
    empty_directory(artifacts_directory)
    async with (
        run_booted_app(
            settings=settings, acknowledge_seconds=acknowledge_seconds
        ) as booted,
        open_local_page(browser=browser) as page,
    ):
        owner = DiscordOwner(
            page=page, server=booted.server, command_errors=booted.command_errors
        )
        await owner.open()
        try:
            yield ScenarioApp(
                bot=booted.bot,
                server=booted.server,
                sslv=booted.sslv,
                settings=booted.settings,
                session_factory=booted.session_factory,
                command_errors=booted.command_errors,
                discord=owner,
                steps=ScenarioSteps(
                    directory=artifacts_directory, take_screenshot=owner.screenshot
                ),
            )
        finally:
            write_messages(
                directory=artifacts_directory,
                sent_messages=booted.server.sent_messages,
            )
