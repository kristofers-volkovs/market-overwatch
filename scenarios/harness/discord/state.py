"""What Discord keeps: messages and interactions, and the JSON it answers them with."""

import asyncio
import itertools
import time
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from scenarios.harness.discord.rules import EPHEMERAL, LOADING
from scenarios.harness.ids import APPLICATION_ID, CHANNEL_ID, USER_ID

# Documented: resources/message (Message Types).
DEFAULT_MESSAGE = 0
CHAT_INPUT_COMMAND_MESSAGE = 20

# Documented: reference (Snowflakes).
DISCORD_EPOCH_MILLISECONDS = 1420070400000
SNOWFLAKE_COUNTER_BITS = 22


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


@dataclass(slots=True, kw_only=True)
class Message:
    id: int
    content: str
    components: list[dict[str, Any]]
    flags: int
    files: dict[str, bytes]
    posted_at: datetime
    command_label: str | None  # "/overwatch add" when a command's reply
    from_interaction: bool  # False for a channel post
    is_follow_up: bool  # sent after the reply; not one that fills a deferred reply

    @property
    def ephemeral(self) -> bool:
        return bool(self.flags & EPHEMERAL)

    @property
    def loading(self) -> bool:
        return bool(self.flags & LOADING)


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
