"""Invoke slash commands the way Discord would and return the bot's reply."""

import asyncio
import itertools
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, cast

import discord
from discord import app_commands

from src.discord_bot import OverwatchBot
from tests.scenarios.harness.errors import ScenarioHarnessError
from tests.scenarios.harness.fake_discord import ChannelMessage, FakeDiscordServer
from tests.scenarios.harness.ids import APPLICATION_ID, CHANNEL_ID, USER_ID

if TYPE_CHECKING:
    # discord.types modules are circular at runtime; typing only.
    from discord.types.gateway import InteractionCreateEvent

REPLY_TIMEOUT_SECONDS = 5.0
CHANNEL_MESSAGE_TIMEOUT_SECONDS = 5.0
FIRST_INTERACTION_ID = 920000000000000001
EPHEMERAL_FLAG = 64
SLASH_COMMAND_INTERACTION = 2
CHAT_INPUT_COMMAND = 1
GUILD_TEXT_CHANNEL = 0
# Discord application command option types.
STRING_OPTION = 3
INTEGER_OPTION = 4
BOOLEAN_OPTION = 5
NUMBER_OPTION = 10
# What the bot may do in the scenario channel: enough for /scrape to post its CSV.
BOT_CHANNEL_PERMISSIONS = discord.Permissions(
    view_channel=True, send_messages=True, attach_files=True
)


@dataclass(frozen=True, slots=True, kw_only=True)
class Reply:
    type: int
    content: str | None
    ephemeral: bool
    payload: dict[str, Any]


def option_type(value: str | int | float | bool) -> int:
    # bool before int: bool is a subclass of int.
    if isinstance(value, bool):
        return BOOLEAN_OPTION
    if isinstance(value, int):
        return INTEGER_OPTION
    if isinstance(value, float):
        return NUMBER_OPTION
    return STRING_OPTION


def interaction_create_payload(
    *,
    interaction_id: int,
    token: str,
    guild_id: int,
    user_id: int,
    command: dict[str, Any],
    options: dict[str, str | int | float | bool],
) -> dict[str, Any]:
    """A guild slash-command INTERACTION_CREATE with the keys discord.py 2.7.1 requires."""
    return {
        "id": str(interaction_id),
        "application_id": str(APPLICATION_ID),
        "type": SLASH_COMMAND_INTERACTION,
        "token": token,
        "version": 1,
        "guild_id": str(guild_id),
        "channel_id": str(CHANNEL_ID),
        "channel": {
            "id": str(CHANNEL_ID),
            "type": GUILD_TEXT_CHANNEL,
            "guild_id": str(guild_id),
            "name": "scenario",
            "position": 0,
        },
        "member": {
            "user": {
                "id": str(user_id),
                "username": f"scenario-user-{user_id}",
                "discriminator": "0",
                "avatar": None,
            },
            "roles": [],
            "joined_at": "2026-01-01T00:00:00+00:00",
            "deaf": False,
            "mute": False,
            "permissions": "0",
            "flags": 0,
        },
        "app_permissions": str(BOT_CHANNEL_PERMISSIONS.value),
        "locale": "en-US",
        "guild_locale": "en-US",
        "entitlements": [],
        "authorizing_integration_owners": {},
        "context": 0,
        "attachment_size_limit": 10485760,
        "data": {
            "id": command["id"],
            "name": command["name"],
            "type": CHAT_INPUT_COMMAND,
            "guild_id": str(guild_id),
            "options": [
                {"name": name, "type": option_type(value), "value": value}
                for name, value in options.items()
            ],
        },
    }


class DiscordDriver:
    """Feeds interactions into the real command tree; replies come from the fake server."""

    def __init__(
        self, *, bot: OverwatchBot, server: FakeDiscordServer, guild_id: int
    ) -> None:
        self.__bot = bot
        self.__server = server
        self.__guild_id = guild_id
        self.__interaction_ids = itertools.count(FIRST_INTERACTION_ID)
        self.__read_channel_messages = 0
        self.__command_errors: dict[
            int, asyncio.Future[app_commands.AppCommandError]
        ] = {}
        original_on_error = bot.tree.on_error

        async def record_command_error(
            interaction: discord.Interaction[OverwatchBot],
            error: app_commands.AppCommandError,
        ) -> None:
            pending_error = self.__command_errors.get(interaction.id)
            if pending_error is not None and not pending_error.done():
                pending_error.set_result(error)
            await original_on_error(interaction, error)

        bot.tree.error(record_command_error)

    @property
    def registered_commands(self) -> list[dict[str, Any]]:
        return self.__server.synced_commands(guild_id=self.__guild_id)

    async def invoke(self, name: str, /, **options: str | int | float | bool) -> Reply:
        """Invoke as the owner, USER_ID."""
        return await self.invoke_as(USER_ID, name, **options)

    async def invoke_as(
        self, user_id: int, name: str, /, **options: str | int | float | bool
    ) -> Reply:
        command = self.__find_command(name=name)
        interaction_id = next(self.__interaction_ids)
        payload = interaction_create_payload(
            interaction_id=interaction_id,
            token=f"scenario-interaction-token-{interaction_id}",
            guild_id=self.__guild_id,
            user_id=user_id,
            command=command,
            options=options,
        )
        command_error = asyncio.get_running_loop().create_future()
        self.__command_errors[interaction_id] = command_error
        callback_task = asyncio.create_task(
            self.__server.wait_for_callback(interaction_id=interaction_id)
        )
        try:
            # The one private discord.py entry point: the gateway would call it.
            self.__bot._connection.parse_interaction_create(
                cast("InteractionCreateEvent", payload)
            )
            await asyncio.wait(
                {callback_task, command_error},
                timeout=REPLY_TIMEOUT_SECONDS,
                return_when=asyncio.FIRST_COMPLETED,
            )
        finally:
            del self.__command_errors[interaction_id]
            callback_task.cancel()
            await asyncio.gather(callback_task, return_exceptions=True)

        if command_error.done():
            error = command_error.result()
            cause = (
                error.original
                if isinstance(error, app_commands.CommandInvokeError)
                else error
            )
            raise ScenarioHarnessError(
                f"/{name} raised {type(cause).__name__}: {cause}"
            ) from cause
        if callback_task.cancelled():
            raise ScenarioHarnessError(
                f"/{name} sent no reply within {REPLY_TIMEOUT_SECONDS} seconds; "
                "the bot may have raised outside the command tree, check the captured log"
            )
        body: dict[str, Any] = callback_task.result().body
        data: dict[str, Any] = body.get("data", {})
        return Reply(
            type=body["type"],
            content=data.get("content"),
            ephemeral=bool(data.get("flags", 0) & EPHEMERAL_FLAG),
            payload=body,
        )

    async def wait_for_channel_message(
        self, *, timeout_seconds: float = CHANNEL_MESSAGE_TIMEOUT_SECONDS
    ) -> ChannelMessage:
        """The next message in CHANNEL_ID this driver has not returned yet."""
        try:
            async with asyncio.timeout(timeout_seconds):
                message = await self.__server.wait_for_channel_message(
                    channel_id=CHANNEL_ID, index=self.__read_channel_messages
                )
        except TimeoutError:
            raise ScenarioHarnessError(
                f"no message in channel {CHANNEL_ID} within {timeout_seconds} seconds; "
                "a background task may have failed, check the captured log"
            ) from None
        self.__read_channel_messages += 1
        return message

    def __find_command(self, *, name: str) -> dict[str, Any]:
        commands = self.registered_commands
        for command in commands:
            if command["name"] == name:
                return command
        synced_names = ", ".join(command["name"] for command in commands)
        raise ScenarioHarnessError(
            f"command {name!r} was never synced; synced commands: {synced_names}"
        )
