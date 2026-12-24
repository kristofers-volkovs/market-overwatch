"""What the harness knows of how discord.py works inside: check it at every upgrade."""

import asyncio
from collections.abc import Awaitable, Callable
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

from scenarios.harness.errors import ScenarioHarnessError
from src.discord_bot import OverwatchBot

# How discord.py 2.7.1 names the tasks it handles interactions in.
HANDLER_TASK_NAMES = (
    "CommandTree-invoker",
    "discord-ui-view-dispatch-",
    "discord-ui-modal-dispatch-",
)
DISCORD_PACKAGE = str(Path(discord.__file__).parent)


def patch_discord_addresses(
    *, base_url: str, gateway_url: str, patches: pytest.MonkeyPatch
) -> None:
    """Patch discord.py's REST and gateway addresses."""
    # Patching BASE reaches interaction replies only while webhooks share this Route.
    # Read through vars(): Route is imported there but not in the module's __all__.
    if vars(discord.webhook.async_)["Route"] is not discord.http.Route:
        raise ScenarioHarnessError(
            "discord.webhook.async_.Route is not discord.http.Route: "
            "interaction replies would bypass the fake Discord server"
        )
    patches.setattr(discord.http.Route, "BASE", base_url)
    patches.setattr(
        discord.gateway.DiscordWebSocket, "DEFAULT_GATEWAY", yarl.URL(gateway_url)
    )


def report_callback_errors(
    *, report_problem: Callable[[str], None], patches: pytest.MonkeyPatch
) -> None:
    """Patch discord.py's `on_error` of views and modals.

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
        patches.setattr(view_class, "on_error", reporting(view_class.on_error))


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


async def cancel_discord_tasks(*, except_for: asyncio.Task[None]) -> None:
    """End what a closed bot would leave running.

    That is the wait before `on_ready` (2 seconds) and unfinished handlers.
    """
    leftover_tasks = {
        task
        for task in asyncio.all_tasks()
        if task is not except_for and is_discord_task(task)
    }
    for task in leftover_tasks:
        task.cancel()
    await asyncio.gather(*leftover_tasks, return_exceptions=True)


def is_discord_task(task: asyncio.Task[Any]) -> bool:
    code = getattr(task.get_coro(), "cr_code", None)
    return code is not None and code.co_filename.startswith(DISCORD_PACKAGE)
