"""Invoke slash commands and use message components the way Discord would."""

import asyncio
import itertools
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, cast

import discord
from discord import app_commands

from scenarios.harness.errors import ScenarioHarnessError
from scenarios.harness.fake_discord import (
    ChannelMessage,
    FakeDiscordServer,
    message_object,
)
from scenarios.harness.ids import APPLICATION_ID, CHANNEL_ID, USER_ID
from src.discord_bot import OverwatchBot

if TYPE_CHECKING:
    # discord.types modules are circular at runtime; typing only.
    from discord.types.gateway import InteractionCreateEvent

REPLY_TIMEOUT_SECONDS = 5.0
CHANNEL_MESSAGE_TIMEOUT_SECONDS = 5.0
FIRST_INTERACTION_ID = 920000000000000001
EPHEMERAL_FLAG = 64
# Discord interaction types.
SLASH_COMMAND_INTERACTION = 2
COMPONENT_INTERACTION = 3
MODAL_SUBMIT_INTERACTION = 5
# Discord interaction callback types.
UPDATE_MESSAGE_REPLY = 7
MODAL_REPLY = 9
CHAT_INPUT_COMMAND = 1
GUILD_TEXT_CHANNEL = 0
# Discord component types.
ACTION_ROW = 1
BUTTON = 2
STRING_SELECT = 3
TEXT_INPUT = 4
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
    interaction_token: str


@dataclass(frozen=True, slots=True, kw_only=True)
class PromptMessage:
    """A message with components, as the bot last sent it."""

    id: int
    content: str
    components: list[dict[str, Any]]  # action rows as the bot sent them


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
    interaction_type: int,
    data: dict[str, Any],
    message: PromptMessage | None,
) -> dict[str, Any]:
    """A guild INTERACTION_CREATE with the keys discord.py 2.7.1 requires.

    A component or modal interaction carries the message it came from: discord.py's
    view store looks the view up by that message's id.
    """
    payload: dict[str, Any] = {
        "id": str(interaction_id),
        "application_id": str(APPLICATION_ID),
        "type": interaction_type,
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
        "data": data,
    }
    if message is not None:
        payload["message"] = message_object(
            message_id=message.id,
            channel_id=CHANNEL_ID,
            content=message.content,
            components=message.components,
            attachments=[],
        )
    return payload


def slash_command_data(
    *,
    command: dict[str, Any],
    guild_id: int,
    options: dict[str, str | int | float | bool],
) -> dict[str, Any]:
    return {
        "id": command["id"],
        "name": command["name"],
        "type": CHAT_INPUT_COMMAND,
        "guild_id": str(guild_id),
        "options": [
            {"name": name, "type": option_type(value), "value": value}
            for name, value in options.items()
        ],
    }


def components_of_type(
    *, rows: list[dict[str, Any]], component_type: int
) -> list[dict[str, Any]]:
    """Components of one type inside action rows, in order."""
    return [
        component
        for row in rows
        if row["type"] == ACTION_ROW
        for component in row["components"]
        if component["type"] == component_type
    ]


def select_value(*, select: dict[str, Any], value: str) -> str:
    """An option's value, matched by value first, then by label."""
    options: list[dict[str, Any]] = select["options"]
    for option in options:
        if option["value"] == value:
            return value
    for option in options:
        if option["label"] == value:
            return str(option["value"])
    present = ", ".join(f"{option['label']} ({option['value']})" for option in options)
    raise ScenarioHarnessError(
        f"no option {value!r} in select {select.get('placeholder')!r}; "
        f"options present: {present}"
    )


class DiscordDriver:
    """Feeds interactions into the real bot; replies come from the fake server."""

    def __init__(
        self, *, bot: OverwatchBot, server: FakeDiscordServer, guild_id: int
    ) -> None:
        self.__bot = bot
        self.__server = server
        self.__guild_id = guild_id
        self.__interaction_ids = itertools.count(FIRST_INTERACTION_ID)
        self.__read_channel_messages = 0
        # Tasks the bot started to handle interactions, awaited before the next click.
        self.__handler_tasks: set[asyncio.Task[Any]] = set()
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
        """Invoke as USER_ID."""
        command = self.__find_command(name=name)
        interaction_id = next(self.__interaction_ids)
        command_error = asyncio.get_running_loop().create_future()
        self.__command_errors[interaction_id] = command_error
        try:
            reply = await self.__interact(
                interaction_id=interaction_id,
                interaction_type=SLASH_COMMAND_INTERACTION,
                data=slash_command_data(
                    command=command, guild_id=self.__guild_id, options=options
                ),
                message=None,
                command_error=command_error,
            )
        finally:
            del self.__command_errors[interaction_id]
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
        if reply is None:
            raise ScenarioHarnessError(
                f"/{name} sent no reply within {REPLY_TIMEOUT_SECONDS} seconds; "
                "the bot may have raised outside the command tree, check the captured log"
            )
        return reply

    async def wait_for_original_response(self, *, reply: Reply) -> PromptMessage:
        """The message a deferred reply became, as the bot last edited it."""
        try:
            async with asyncio.timeout(REPLY_TIMEOUT_SECONDS):
                message = await self.__server.wait_for_original_response(
                    token=reply.interaction_token
                )
        except TimeoutError:
            raise ScenarioHarnessError(
                f"the original response was not edited within {REPLY_TIMEOUT_SECONDS} "
                "seconds; check the captured log"
            ) from None
        return PromptMessage(
            id=int(message["id"]),
            content=message["content"],
            components=message["components"],
        )

    async def click(self, *, message: PromptMessage, label: str) -> Reply:
        """Click the button with this label on the message."""
        buttons = components_of_type(rows=message.components, component_type=BUTTON)
        button = next(
            (button for button in buttons if button.get("label") == label), None
        )
        if button is None:
            present = ", ".join(str(button.get("label")) for button in buttons)
            raise ScenarioHarnessError(
                f"no button {label!r} on message {message.id}; buttons present: {present}"
            )
        return await self.__interact_with_message(
            interaction_type=COMPONENT_INTERACTION,
            message=message,
            data={"custom_id": button["custom_id"], "component_type": BUTTON},
            description=f"button {label!r}",
        )

    async def choose(
        self, *, message: PromptMessage, placeholder: str, value: str
    ) -> Reply:
        """Pick one option, by value or else by label, in the select with this placeholder."""
        selects = components_of_type(
            rows=message.components, component_type=STRING_SELECT
        )
        select = next(
            (select for select in selects if select.get("placeholder") == placeholder),
            None,
        )
        if select is None:
            present = ", ".join(str(select.get("placeholder")) for select in selects)
            raise ScenarioHarnessError(
                f"no select {placeholder!r} on message {message.id}; "
                f"selects present: {present}"
            )
        return await self.__interact_with_message(
            interaction_type=COMPONENT_INTERACTION,
            message=message,
            data={
                "custom_id": select["custom_id"],
                "component_type": STRING_SELECT,
                "values": [select_value(select=select, value=value)],
            },
            description=f"select {placeholder!r}",
        )

    async def submit_modal(
        self, *, message: PromptMessage, modal: Reply, values: Sequence[str]
    ) -> Reply:
        """Submit the modal `modal` opened, one value per text input in its order."""
        if modal.type != MODAL_REPLY:
            raise ScenarioHarnessError(
                f"reply of type {modal.type} is not a modal (type {MODAL_REPLY})"
            )
        modal_data: dict[str, Any] = modal.payload["data"]
        text_inputs = components_of_type(
            rows=modal_data["components"], component_type=TEXT_INPUT
        )
        if len(values) != len(text_inputs):
            labels = ", ".join(
                str(text_input.get("label")) for text_input in text_inputs
            )
            raise ScenarioHarnessError(
                f"modal {modal_data.get('title')!r} has {len(text_inputs)} inputs "
                f"({labels}), got {len(values)} values"
            )
        return await self.__interact_with_message(
            interaction_type=MODAL_SUBMIT_INTERACTION,
            data={
                "custom_id": modal_data["custom_id"],
                "components": [
                    {
                        "type": ACTION_ROW,
                        "components": [
                            {
                                "type": TEXT_INPUT,
                                "custom_id": text_input["custom_id"],
                                "value": value,
                            }
                        ],
                    }
                    for text_input, value in zip(text_inputs, values, strict=True)
                ],
            },
            message=message,
            description=f"modal {modal_data.get('title')!r}",
        )

    def message_from(self, *, reply: Reply, previous: PromptMessage) -> PromptMessage:
        """The message `previous` is after a type 7 reply edited it in place."""
        if reply.type != UPDATE_MESSAGE_REPLY:
            raise ScenarioHarnessError(
                f"reply of type {reply.type} does not update the message "
                f"(type {UPDATE_MESSAGE_REPLY})"
            )
        data: dict[str, Any] = reply.payload.get("data", {})
        return PromptMessage(
            id=previous.id,
            content=(data.get("content") or "")
            if "content" in data
            else previous.content,
            components=data.get("components", previous.components),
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

    async def __wait_for_handlers(self) -> None:
        """Wait until the bot has finished handling earlier interactions.

        The fake answers a request before the bot reads the answer, and discord.py
        stores a sent view or modal only after reading it. A person never clicks
        that fast; a scenario would, and the click would reach no view.
        """
        running = {task for task in self.__handler_tasks if not task.done()}
        self.__handler_tasks = running
        if not running:
            return
        _, still_running = await asyncio.wait(running, timeout=REPLY_TIMEOUT_SECONDS)
        if still_running:
            raise ScenarioHarnessError(
                "the bot was still handling an earlier interaction after "
                f"{REPLY_TIMEOUT_SECONDS} seconds; check the captured log"
            )
        self.__handler_tasks.clear()

    async def __interact_with_message(
        self,
        *,
        interaction_type: int,
        data: dict[str, Any],
        message: PromptMessage,
        description: str,
    ) -> Reply:
        """A component or modal interaction on `message`, once earlier ones are handled."""
        await self.__wait_for_handlers()
        reply = await self.__interact(
            interaction_id=next(self.__interaction_ids),
            interaction_type=interaction_type,
            data=data,
            message=message,
            command_error=None,
        )
        if reply is None:
            raise ScenarioHarnessError(
                f"{description} got no reply within {REPLY_TIMEOUT_SECONDS} seconds; "
                "its callback may have raised, check the captured log"
            )
        return reply

    async def __interact(
        self,
        *,
        interaction_id: int,
        interaction_type: int,
        data: dict[str, Any],
        message: PromptMessage | None,
        command_error: asyncio.Future[app_commands.AppCommandError] | None,
    ) -> Reply | None:
        """Hand the interaction to the bot; its first reply, or None after the timeout.

        Returns early, also None, once `command_error` is done.
        """
        token = f"scenario-interaction-token-{interaction_id}"
        payload = interaction_create_payload(
            interaction_id=interaction_id,
            token=token,
            guild_id=self.__guild_id,
            user_id=USER_ID,
            interaction_type=interaction_type,
            data=data,
            message=message,
        )
        callback_task = asyncio.create_task(
            self.__server.wait_for_callback(interaction_id=interaction_id)
        )
        waited_for: set[asyncio.Future[Any]] = {callback_task}
        if command_error is not None:
            waited_for.add(command_error)
        try:
            tasks_before = asyncio.all_tasks()
            # The one private discord.py entry point: the gateway would call it.
            self.__bot._connection.parse_interaction_create(
                cast("InteractionCreateEvent", payload)
            )
            # It starts the handler tasks synchronously.
            self.__handler_tasks |= asyncio.all_tasks() - tasks_before
            await asyncio.wait(
                waited_for,
                timeout=REPLY_TIMEOUT_SECONDS,
                return_when=asyncio.FIRST_COMPLETED,
            )
        finally:
            callback_task.cancel()
            await asyncio.gather(callback_task, return_exceptions=True)
        if callback_task.cancelled():
            return None
        body: dict[str, Any] = callback_task.result().body
        reply_data: dict[str, Any] = body.get("data") or {}
        return Reply(
            type=body["type"],
            content=reply_data.get("content"),
            ephemeral=bool((reply_data.get("flags") or 0) & EPHEMERAL_FLAG),
            payload=body,
            interaction_token=token,
        )

    def __find_command(self, *, name: str) -> dict[str, Any]:
        commands = self.registered_commands
        for command in commands:
            if command["name"] == name:
                return command
        synced_names = ", ".join(command["name"] for command in commands)
        raise ScenarioHarnessError(
            f"command {name!r} was never synced; synced commands: {synced_names}"
        )
