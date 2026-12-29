"""Boot the real application against the fake Discord, the fake ss.lv and its own database."""

import asyncio
from collections.abc import AsyncGenerator
from contextlib import (
    AbstractAsyncContextManager,
    AsyncExitStack,
    asynccontextmanager,
    nullcontext,
)
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from playwright.async_api import Browser
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from scenarios.harness.browser import open_local_page
from scenarios.harness.database import drop_database, recreate_database
from scenarios.harness.discord.owner import DiscordOwner
from scenarios.harness.discord.rules import REPLY_DEADLINE_SECONDS
from scenarios.harness.discord.server import FakeDiscordServer
from scenarios.harness.discord_py import (
    HANDLER_TASK_NAMES,
    cancel_discord_tasks,
    patch_discord_addresses,
    record_command_errors,
    report_callback_errors,
)
from scenarios.harness.errors import ScenarioHarnessError
from scenarios.harness.fake_sslv import FakeSslvSite
from scenarios.harness.ids import GUILD_ID, SCENARIO_DATABASE_NAME
from scenarios.harness.steps import (
    ScenarioSteps,
    empty_directory,
    write_recorded_messages,
)
from scenarios.harness.video import SILENT_NARRATOR, VideoNarrator, record_video
from src.app import SCAN_WORKER_TASK_NAME_PREFIX
from src.composition import build_app
from src.configs import Settings
from src.discord_bot import OverwatchBot

SCANS_END_TIMEOUT_SECONDS = 5.0
CONNECT_TIMEOUT_SECONDS = 10.0
HANDLERS_END_TIMEOUT_SECONDS = 5.0


@dataclass(frozen=True, slots=True, kw_only=True)
class BootedApp:
    bot: OverwatchBot
    server: FakeDiscordServer
    sslv: FakeSslvSite
    settings: Settings
    session_factory: async_sessionmaker[AsyncSession]
    command_errors: list[Exception]  # causes of errors from the command tree

    async def wait_for_scans_to_end(self) -> None:
        """Wait until no scan runs or waits, past the last channel message of any."""
        try:
            async with asyncio.timeout(SCANS_END_TIMEOUT_SECONDS):
                while True:
                    if workers := tasks_named((SCAN_WORKER_TASK_NAME_PREFIX,)):
                        await asyncio.wait(workers)
                        continue
                    # A worker that has just ended starts the next scan in the loop's
                    # next round.
                    await asyncio.sleep(0)
                    if not tasks_named((SCAN_WORKER_TASK_NAME_PREFIX,)):
                        return
        except TimeoutError:
            raise ScenarioHarnessError(
                f"the scans did not end within {SCANS_END_TIMEOUT_SECONDS} seconds"
            ) from None


@dataclass(frozen=True, slots=True, kw_only=True)
class ScenarioApp(BootedApp):
    """The booted application with the owner at the look-alike page."""

    owner: DiscordOwner
    steps: ScenarioSteps

    def step(self, title: str) -> AbstractAsyncContextManager[None]:
        """A named step; it ends with a screenshot, also when it fails."""
        return self.steps.step(title)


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


async def wait_until_connected(
    *, bot_task: asyncio.Task[None], connected: asyncio.Event, timeout_seconds: float
) -> None:
    """Wait for the running bot to connect; raise what stopped it, if anything did."""
    connecting = asyncio.create_task(connected.wait())
    try:
        await asyncio.wait(
            {bot_task, connecting},
            timeout=timeout_seconds,
            return_when=asyncio.FIRST_COMPLETED,
        )
    finally:
        connecting.cancel()
    require_bot_running(bot_task)
    if not connected.is_set():
        raise ScenarioHarnessError(
            "the bot did not connect to the fake gateway"
            f" within {timeout_seconds} seconds"
        )


def require_bot_running(bot_task: asyncio.Task[None]) -> None:
    if bot_task.done():
        bot_task.result()
        raise ScenarioHarnessError("the bot stopped on its own")


async def wait_for_handlers(
    *, timeout_seconds: float = HANDLERS_END_TIMEOUT_SECONDS
) -> None:
    """Wait until every interaction is handled; one that hangs is an error."""
    unfinished = await wait_for_tasks(
        name_prefixes=HANDLER_TASK_NAMES, timeout_seconds=timeout_seconds
    )
    if unfinished:
        raise ScenarioHarnessError(
            f"the bot was still handling interactions after {timeout_seconds}"
            f" seconds: {', '.join(unfinished)}"
        )


def tasks_named(name_prefixes: tuple[str, ...]) -> list[asyncio.Task[Any]]:
    return [
        task
        for task in asyncio.all_tasks()
        if task.get_name().startswith(name_prefixes)
    ]


async def wait_for_tasks(
    *, name_prefixes: tuple[str, ...], timeout_seconds: float
) -> list[str]:
    """Wait for the tasks named so; the names of those that did not end."""
    tasks = tasks_named(name_prefixes)
    if not tasks:
        return []
    _, still_running = await asyncio.wait(tasks, timeout=timeout_seconds)
    return sorted(task.get_name() for task in still_running)


async def stop_bot(*, bot: OverwatchBot, bot_task: asyncio.Task[None]) -> None:
    """Close the bot, connected or not, and end what discord.py left running."""
    await cancel_discord_tasks(except_for=bot_task)
    await bot.close()
    # A bot that never connected sleeps between attempts, closed or not.
    bot_task.cancel()
    await asyncio.wait({bot_task})


def error_that_stopped(bot_task: asyncio.Task[None]) -> BaseException | None:
    """What ended the bot's task, when that was not the teardown."""
    if not bot_task.done() or bot_task.cancelled():
        return None
    return bot_task.exception()


@asynccontextmanager
async def run_booted_app(
    *,
    settings: Settings,
    reply_deadline_seconds: float = REPLY_DEADLINE_SECONDS,
    connect_timeout_seconds: float = CONNECT_TIMEOUT_SECONDS,
    handlers_end_timeout_seconds: float = HANDLERS_END_TIMEOUT_SECONDS,
) -> AsyncGenerator[BootedApp]:
    """Fresh database, fake Discord and ss.lv, the real application connected.

    Raises at the end for an interaction handler that hangs, and for problems nobody
    expected: what the fake Discord met, and errors in callbacks.
    """
    require_scenario_settings(settings=settings)
    server = FakeDiscordServer(reply_deadline_seconds=reply_deadline_seconds)
    bot_task: asyncio.Task[None] | None = None
    try:
        async with AsyncExitStack() as teardown:
            await recreate_database(settings=settings)
            teardown.push_async_callback(drop_database, settings=settings)

            await server.start()
            teardown.push_async_callback(server.stop)
            patches = teardown.enter_context(pytest.MonkeyPatch.context())
            patch_discord_addresses(
                base_url=server.base_url,
                gateway_url=server.gateway_url,
                patches=patches,
            )
            report_callback_errors(
                report_problem=server.report_problem, patches=patches
            )

            sslv = FakeSslvSite()
            application = await teardown.enter_async_context(
                build_app(settings=settings, sslv_transport=sslv.transport)
            )
            bot = await teardown.enter_async_context(application.bot)
            command_errors = record_command_errors(bot=bot)
            bot_task = asyncio.create_task(
                bot.start(settings.DISCORD_BOT_TOKEN.get_secret_value())
            )
            teardown.push_async_callback(stop_bot, bot=bot, bot_task=bot_task)
            await wait_until_connected(
                bot_task=bot_task,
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
            require_bot_running(bot_task)
            await wait_for_handlers(timeout_seconds=handlers_end_timeout_seconds)
    # pytest's own failures (pytest.fail, pytest.raises) are no Exception.
    except (Exception, pytest.fail.Exception) as exc:
        bot_error = None if bot_task is None else error_that_stopped(bot_task)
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
    video_path: Path | None = None,
    reply_deadline_seconds: float = REPLY_DEADLINE_SECONDS,
) -> AsyncGenerator[ScenarioApp]:
    """The booted application, and its look-alike page open in the browser.

    The directory is emptied first; screenshots and the bot's messages are left in it.
    With a video path the scenario is recorded, slowed down for a person to follow.
    """
    empty_directory(artifacts_directory)
    async with (
        run_booted_app(
            settings=settings, reply_deadline_seconds=reply_deadline_seconds
        ) as booted,
        open_local_page(
            browser=browser, allow_inline_styles=video_path is not None
        ) as page,
    ):
        narrator = SILENT_NARRATOR if video_path is None else VideoNarrator(page=page)
        owner = DiscordOwner(
            page=page,
            server=booted.server,
            command_errors=booted.command_errors,
            narrator=narrator,
        )
        await owner.open()
        recording = (
            nullcontext()
            if video_path is None
            else record_video(page=page, path=video_path)
        )
        try:
            async with recording:
                yield ScenarioApp(
                    bot=booted.bot,
                    server=booted.server,
                    sslv=booted.sslv,
                    settings=booted.settings,
                    session_factory=booted.session_factory,
                    command_errors=booted.command_errors,
                    owner=owner,
                    steps=ScenarioSteps(
                        directory=artifacts_directory,
                        take_screenshot=owner.screenshot,
                        narrator=narrator,
                    ),
                )
        finally:
            write_recorded_messages(
                directory=artifacts_directory,
                messages=booted.server.recorded_messages,
            )
