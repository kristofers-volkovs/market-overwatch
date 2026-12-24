"""What Discord keeps: messages and interactions, and the JSON it answers them with."""

import asyncio
import itertools
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from enum import Enum, auto
from typing import Any

from scenarios.harness.discord.rules import (
    CHANNEL_MESSAGE_FLAGS,
    DEFERRED_REPLY_FLAGS,
    EDIT_FLAGS,
    EPHEMERAL,
    LOADING,
    REPLY_FLAGS,
    SUPPRESS_EMBEDS,
    check_flags,
    check_message,
)
from scenarios.harness.errors import ScenarioHarnessError
from scenarios.harness.ids import APPLICATION_ID, CHANNEL_ID, USER_ID

# Documented: resources/message (Message Types).
DEFAULT_MESSAGE = 0
CHAT_INPUT_COMMAND_MESSAGE = 20

# Documented: reference (Snowflakes).
DISCORD_EPOCH_MILLISECONDS = 1420070400000
SNOWFLAKE_COUNTER_BITS = 22

HANDLED_MESSAGE_FIELDS = {"content", "components", "flags", "attachments"}
# discord.py sends these; they change nothing a scenario can see.
IGNORED_MESSAGE_FIELDS = {"allowed_mentions", "nonce", "enforce_nonce"}


def user_object(*, user_id: int, username: str) -> dict[str, Any]:
    return {
        "id": str(user_id),
        "username": username,
        "discriminator": "0",
        "avatar": None,
    }


BOT_USER = user_object(user_id=APPLICATION_ID, username="scenario-bot") | {"bot": True}
# The application's and the server's owner, who also starts every interaction.
OWNER_USER = user_object(user_id=USER_ID, username="scenario-owner")


class MessageOrigin(Enum):
    CHANNEL_MESSAGE = auto()  # posted by the bot itself, not for an interaction
    REPLY = auto()
    FOLLOW_UP = auto()  # sent after the reply; not one that fills a deferred reply


@dataclass(slots=True, kw_only=True)
class Message:
    id: int
    content: str
    components: list[dict[str, Any]]
    flags: int
    files: dict[str, bytes]
    posted_at: datetime
    command_label: str | None  # "/overwatch add" when a command's reply
    origin: MessageOrigin

    @property
    def ephemeral(self) -> bool:
        return bool(self.flags & EPHEMERAL)

    @property
    def loading(self) -> bool:
        return bool(self.flags & LOADING)

    @property
    def from_interaction(self) -> bool:
        return self.origin is not MessageOrigin.CHANNEL_MESSAGE


@dataclass(slots=True, kw_only=True)
class Interaction:
    id: int
    token: str
    type: int
    message: Message | None  # the message it is on, then the one it made
    command_label: str | None  # "/overwatch add" when a command
    callback_type: int | None = None
    expired: bool = False
    # Whatever came of it: a reply without success is one problem, not two.
    reply_attempted: bool = False
    # Set once the bot has been sent the answer to its reply, the interaction has
    # expired, or the server stops.
    settled: asyncio.Event = field(default_factory=asyncio.Event)
    # Runs until a reply is accepted, whether or not anyone waits for one.
    deadline: asyncio.TimerHandle | None = None

    def stop_deadline(self) -> None:
        if self.deadline is not None:
            self.deadline.cancel()


@dataclass(frozen=True, slots=True, kw_only=True)
class SentMessage:
    """One message request the fake accepted."""

    payload: dict[str, Any]
    answer: dict[str, Any]


class SnowflakeSource:
    """Ids of the current time: discord.py reads an interaction's expiry from its id."""

    def __init__(self) -> None:
        self.__counter = itertools.count()

    def next(self) -> int:
        milliseconds = int(time.time() * 1000) - DISCORD_EPOCH_MILLISECONDS
        return milliseconds << SNOWFLAKE_COUNTER_BITS | next(self.__counter)


def kept_content(content: str) -> str:
    """The content as Discord keeps it.

    Observed 2026-12-24: spaces and line breaks at both ends are cut off.
    """
    return content.strip()


def kept_components(components: Sequence[dict[str, Any]]) -> list[dict[str, Any]]:
    """Components as Discord keeps them, from what the bot sent.

    Documented: components/reference, a component without an `id` gets the next number.
    Observed 2026-12-23: `disabled: false` and `required` are left out.
    Observed 2026-12-24: so is an option's `default: false`.
    Assumed: `default: true` is kept.
    """
    numbers = itertools.count(1)

    def kept(component: dict[str, Any]) -> dict[str, Any]:
        result = {"id": next(numbers)} | component
        result.pop("required", None)
        if not result.get("disabled"):
            result.pop("disabled", None)
        if "components" in result:
            result["components"] = [kept(nested) for nested in result["components"]]
        if "options" in result:
            result["options"] = [kept_option(option) for option in result["options"]]
        return result

    return [kept(component) for component in components]


def kept_option(option: dict[str, Any]) -> dict[str, Any]:
    return {name: value for name, value in option.items() if name != "default" or value}


def require_supported_fields(payload: Mapping[str, Any]) -> None:
    unsupported = [
        field
        for field, value in payload.items()
        if value and field not in HANDLED_MESSAGE_FIELDS | IGNORED_MESSAGE_FIELDS
    ]
    if unsupported:
        raise ScenarioHarnessError(f"unsupported message fields: {unsupported}")


class MessageStore:
    """The channel's messages; whatever is sent or edited is held to the rules."""

    def __init__(self, *, snowflakes: SnowflakeSource) -> None:
        self.__snowflakes = snowflakes
        self.__messages: list[Message] = []

    @property
    def all(self) -> list[Message]:
        return list(self.__messages)

    def find(self, message_id: int) -> Message:
        for message in self.__messages:
            if message.id == message_id:
                return message
        raise ScenarioHarnessError(f"no message {message_id} in the channel")

    def send(
        self,
        *,
        payload: Mapping[str, Any],
        files: dict[str, bytes],
        origin: MessageOrigin,
        command_label: str | None = None,
    ) -> Message:
        require_supported_fields(payload)
        flags = payload.get("flags") or 0
        is_channel_message = origin is MessageOrigin.CHANNEL_MESSAGE
        check_flags(
            flags=flags,
            allowed=CHANNEL_MESSAGE_FLAGS if is_channel_message else REPLY_FLAGS,
        )
        check_message(payload=payload, has_files=bool(files))
        return self.__keep(
            content=payload.get("content") or "",
            components=payload.get("components") or [],
            flags=flags,
            files=files,
            origin=origin,
            command_label=command_label,
        )

    def defer(self, *, flags: int, command_label: str | None) -> Message:
        """A reply that is "thinking" until its first edit."""
        check_flags(flags=flags, allowed=DEFERRED_REPLY_FLAGS)
        return self.__keep(
            content="",
            components=[],
            flags=flags | LOADING,
            files={},
            origin=MessageOrigin.REPLY,
            command_label=command_label,
        )

    def edit(
        self, *, message: Message, payload: Mapping[str, Any], files: dict[str, bytes]
    ) -> None:
        """Change the message, or fill a deferred reply.

        What the payload leaves out stays as it was.
        """
        require_supported_fields(payload)
        kept_files = message.files
        if payload.get("attachments") is not None:
            # Documented: resources/message, an edit lists every file that stays.
            listed = {attachment["filename"] for attachment in payload["attachments"]}
            kept_files = {
                name: content for name, content in kept_files.items() if name in listed
            }
        left_files = kept_files | files
        left: dict[str, Any] = {
            "content": message.content,
            "components": message.components,
        } | {
            field: payload[field]
            for field in ("content", "components")
            if field in payload
        }
        check_message(payload=left, has_files=bool(left_files))
        if "flags" in payload:
            flags: int = payload["flags"] or 0
            check_flags(flags=flags & ~message.flags, allowed=EDIT_FLAGS)
            message.flags = message.flags & ~SUPPRESS_EMBEDS | flags
        message.content = kept_content(left["content"] or "")
        if "components" in payload:
            message.components = kept_components(left["components"] or [])
        message.files = left_files
        message.flags &= ~LOADING

    def __keep(
        self,
        *,
        content: str,
        components: list[dict[str, Any]],
        flags: int,
        files: dict[str, bytes],
        origin: MessageOrigin,
        command_label: str | None,
    ) -> Message:
        message = Message(
            id=self.__snowflakes.next(),
            content=kept_content(content),
            components=kept_components(components),
            flags=flags,
            files=files,
            posted_at=datetime.now(UTC),
            command_label=command_label,
            origin=origin,
        )
        self.__messages.append(message)
        return message


def message_object(*, message: Message, attachments_url: str) -> dict[str, Any]:
    """The message as Discord answers it: the keys discord.py 2.7.1 reads."""
    return {
        "id": str(message.id),
        "channel_id": str(CHANNEL_ID),
        "type": (
            DEFAULT_MESSAGE
            if message.command_label is None
            else CHAT_INPUT_COMMAND_MESSAGE
        ),
        "content": message.content,
        "author": BOT_USER,
        "attachments": [
            {
                # Unique in its message only.
                "id": str(message.id + number),
                "filename": filename,
                "size": len(file_bytes),
                "url": f"{attachments_url}/{message.id}/{filename}",
                "proxy_url": f"{attachments_url}/{message.id}/{filename}",
            }
            for number, (filename, file_bytes) in enumerate(message.files.items(), 1)
        ],
        "embeds": [],
        "mentions": [],
        "mention_roles": [],
        "mention_everyone": False,
        "pinned": False,
        "tts": False,
        "timestamp": message.posted_at.isoformat(),
        "edited_timestamp": None,
        "flags": message.flags,
        "components": message.components,
    }
