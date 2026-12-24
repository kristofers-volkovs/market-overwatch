"""`make discord-contract`: the fake Discord compared with the real one.

Posts silent messages to one channel over the REST API and deletes each at once. It
cannot reach modals, reply deadlines or double replies, which need a real interaction.
"""

import asyncio
import json
import secrets
import signal
import sys
from collections.abc import Awaitable, Callable, Mapping, Sequence
from contextlib import suppress
from pathlib import Path
from typing import Any

import httpx
from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from scenarios.harness.discord.rules import (
    EPHEMERAL,
    MAX_BUTTON_LABEL_LENGTH,
    MAX_CONTENT_LENGTH,
    MAX_CUSTOM_ID_LENGTH,
    MAX_OPTION_TEXT_LENGTH,
    MAX_ROW_COMPONENTS,
    MAX_ROWS,
    MAX_SELECT_OPTIONS,
    MAX_SELECT_PLACEHOLDER_LENGTH,
    SUPPRESS_NOTIFICATIONS,
    DiscordRefusal,
    check_message,
)
from scenarios.harness.discord.server import SentMessage
from scenarios.harness.discord.state import LOADING, kept_components, kept_content
from scenarios.harness.steps import ARTIFACTS_DIRECTORY

ENV_FILE = Path(__file__).resolve().parents[1] / ".env"
# The owner approved this channel only.
APPROVED_CHANNEL_ENDING = "spam-1"
API_URL = "https://discord.com/api/v10/"
# Documented: reference (User Agent), the form Discord asks for.
USER_AGENT = "DiscordBot (https://docs.discord.com/developers, 1.0)"
TIMEOUT_SECONDS = 15.0
MAX_ATTEMPTS = 5
RETRY_SECONDS = 1.0
# Discord remembers a nonce for "the past few minutes".
MAX_WAIT_AFTER_LOST_POST_SECONDS = 60.0
# Answers that are about the bot or the channel, not about the message.
NOT_ALLOWED_STATUSES = (401, 403, 404)

AGREES = 0
DIFFERS = 1
NO_CHANNEL = 2
INTERRUPTED = 130

type Payload = dict[str, Any]
type Sleep = Callable[[float], Awaitable[None]]


class ContractError(Exception):
    """The check cannot go on. Never holds an httpx error's text, which may quote the
    Authorization header."""


class ContractSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=ENV_FILE,
        env_ignore_empty=True,
        extra="ignore",
        hide_input_in_errors=True,
    )

    DISCORD_BOT_TOKEN: SecretStr
    DISCORD_CONTRACT_CHANNEL_ID: int | None = None


def button(number: int = 0, **changes: Any) -> Payload:
    return {
        "type": 2,
        "style": 2,
        "label": f"button {number}",
        "custom_id": f"button-{number}",
    } | changes


def select(*options: Payload, **changes: Any) -> Payload:
    return {"type": 3, "custom_id": "select", "options": list(options)} | changes


def option(number: int = 0, **changes: Any) -> Payload:
    return {"label": f"label {number}", "value": f"value {number}"} | changes


def message(*rows: Sequence[Payload]) -> Payload:
    return {
        "content": "text",
        "components": [{"type": 1, "components": list(row)} for row in rows],
    }


def too_long(limit: int) -> str:
    return "x" * (limit + 1)


REFUSED_MESSAGES: dict[str, Payload] = {
    "content over 2000": {"content": too_long(MAX_CONTENT_LENGTH)},
    "more than 5 rows": message(*([button(row)] for row in range(MAX_ROWS + 1))),
    "0 components in a row": message([]),
    "more than 5 components in a row": message(
        [button(number) for number in range(MAX_ROW_COMPONENTS + 1)]
    ),
    "button label over 80": message([button(label=too_long(MAX_BUTTON_LABEL_LENGTH))]),
    "empty custom id": message([button(custom_id="")]),
    "custom id over 100": message([button(custom_id=too_long(MAX_CUSTOM_ID_LENGTH))]),
    "custom id used twice": message([button(1)], [button(2), button(1)]),
    "0 options": message([select()]),
    "more than 25 options": message(
        [select(*(option(number) for number in range(MAX_SELECT_OPTIONS + 1)))]
    ),
    "select placeholder over 150": message(
        [select(option(), placeholder=too_long(MAX_SELECT_PLACEHOLDER_LENGTH))]
    ),
    "empty option label": message([select(option(label=""))]),
    "option label over 100": message(
        [select(option(label=too_long(MAX_OPTION_TEXT_LENGTH)))]
    ),
    "empty option value": message([select(option(value=""))]),
    "option value over 100": message(
        [select(option(value=too_long(MAX_OPTION_TEXT_LENGTH)))]
    ),
    "option value used twice": message(
        [select(option(1, value="same"), option(2, value="same"))]
    ),
    "empty message": {"content": ""},
    "only whitespace": {"content": "  \n "},
}

ACCEPTED_MESSAGES: dict[str, Payload] = {
    "content with spaces around it": {"content": "  x\n  y  "},
    "content with line breaks around it": {"content": "\n\nx\n\ny\n"},
}


class RealChannel:
    """Posts to one channel, and deletes only what it has just posted."""

    def __init__(
        self, *, client: httpx.AsyncClient, channel_id: int, sleep: Sleep
    ) -> None:
        self.__client = client
        self.__channel_path = f"channels/{channel_id}"
        self.__messages_path = f"{self.__channel_path}/messages"
        self.__sleep = sleep
        self.__refused = 0
        self.__posted = 0
        self.__deleted = 0

    @property
    def summary(self) -> str:
        return (
            f"Sent {self.__refused + self.__posted} messages: {self.__refused} refused,"
            f" {self.__posted} posted, {self.__deleted} deleted."
        )

    async def require_approved(self) -> None:
        response = await self.__request(method="GET", path=self.__channel_path)
        if not response.is_success:
            raise ContractError(
                f"Discord does not show the bot the channel: {described(response)}"
            )
        name = response.json().get("name") or ""
        if not name.endswith(APPROVED_CHANNEL_ENDING):
            raise ContractError(
                f"Nothing is posted in the channel {name!r}:"
                f" its name does not end in {APPROVED_CHANNEL_ENDING}."
            )

    async def try_message(self, payload: Payload) -> httpx.Response:
        """Discord's answer to the message, which is gone again by then.

        A cancelled caller too waits until the message is deleted.
        """
        exchange = asyncio.create_task(self.__post_and_delete(payload))
        try:
            response = await asyncio.shield(exchange)
        except asyncio.CancelledError:
            # Its failure has been printed, and the cancellation goes first.
            with suppress(ContractError):
                await exchange
            raise
        if response.status_code in NOT_ALLOWED_STATUSES:
            raise ContractError(
                f"Discord does not let the bot post there: {described(response)}"
            )
        return response

    async def __post_and_delete(self, payload: Payload) -> httpx.Response:
        silent_payload = payload | {
            "flags": payload.get("flags", 0) | SUPPRESS_NOTIFICATIONS,
            "allowed_mentions": {"parse": []},
            # Documented: resources/message (Create Message). Asked again after a lost
            # answer, Discord gives the message it has instead of making another.
            "nonce": secrets.token_hex(12),
            "enforce_nonce": True,
        }
        try:
            response = await self.__request(
                method="POST", path=self.__messages_path, body=silent_payload
            )
            message_id = response.json()["id"] if response.is_success else None
        except BaseException:
            print("A message without a known id may be left: look at the channel.")
            raise
        if message_id is None:
            self.__refused += 1
        else:
            self.__posted += 1
            await self.__delete(message_id)
        return response

    async def __delete(self, message_id: str) -> None:
        try:
            response = await self.__request(
                method="DELETE", path=f"{self.__messages_path}/{message_id}"
            )
            # 404: already gone, as after a delete whose answer was lost.
            if not response.is_success and response.status_code != 404:
                raise ContractError(f"Discord refused a delete: {described(response)}")
        except BaseException:
            print(
                f"Message {message_id} may still be in the channel: delete it by hand."
            )
            raise
        self.__deleted += 1

    async def __request(
        self, *, method: str, path: str, body: Payload | None = None
    ) -> httpx.Response:
        """Ask until Discord answers; not at all, too busy and 5xx are no answers."""
        problem = ""
        wait_seconds = 0.0
        post_may_be_kept = False
        waited_since_lost_post = 0.0
        for attempt in range(MAX_ATTEMPTS):
            if attempt:
                if post_may_be_kept:
                    waited_since_lost_post += wait_seconds
                if waited_since_lost_post > MAX_WAIT_AFTER_LOST_POST_SECONDS:
                    # With its nonce forgotten, the message would be made twice.
                    raise ContractError(
                        f"Too long a wait to ask for a lost {method} again: {problem}"
                    )
                await self.__sleep(wait_seconds)
            wait_seconds = RETRY_SECONDS
            try:
                response = await self.__client.request(method, path, json=body)
            except httpx.RequestError as error:
                problem = type(error).__name__
                post_may_be_kept = method == "POST"
                continue
            if response.status_code == 429:
                wait_seconds = seconds_to_wait(response)
            elif response.is_server_error:
                post_may_be_kept = method == "POST"
            else:
                return response
            problem = f"status {response.status_code}"
        raise ContractError(
            f"No answer from Discord to a {method} in {MAX_ATTEMPTS} tries: {problem}"
        )


def seconds_to_wait(limited: httpx.Response) -> float:
    """What a 429 says; one from in front of Discord may be no JSON."""
    try:
        return float(limited.json()["retry_after"])
    except ValueError, KeyError, TypeError:
        return RETRY_SECONDS


def body_of(response: httpx.Response) -> Any:
    """The JSON, or the text of an answer that is none."""
    try:
        return response.json()
    except ValueError:
        return response.text


def described(response: httpx.Response) -> str:
    return f"{response.status_code} {response.text}"


async def find_differences(
    *,
    client: httpx.AsyncClient,
    channel_id: int,
    recorded: Sequence[SentMessage],
    sleep: Sleep = asyncio.sleep,
) -> list[str]:
    """Where real Discord and the fake disagree, each naming the rule or message.

    Printed as they are found: a run that stops early still shows them.
    """
    channel = RealChannel(client=client, channel_id=channel_id, sleep=sleep)
    await channel.require_approved()
    differences: list[str] = []

    def report(found: Sequence[str]) -> None:
        for difference in found:
            print(difference)
        differences.extend(found)

    try:
        for rule, payload in REFUSED_MESSAGES.items():
            response = await channel.try_message(payload)
            report(refusal_differences(rule=rule, payload=payload, response=response))
        for name, sent in named_messages(recorded).items():
            response = await channel.try_message(message_to_send(sent))
            report(message_differences(name=name, sent=sent, response=response))
    finally:
        print(channel.summary)
    return differences


def refusal_differences(
    *, rule: str, payload: Payload, response: httpx.Response
) -> list[str]:
    if response.is_success:
        return [f"{rule}: Discord accepts it"]
    try:
        check_message(payload=payload, has_files=False)
    except DiscordRefusal as refusal:
        fake_answer = (refusal.status, refusal.body)
    else:
        return [f"{rule}: the fake accepts it, Discord answers {described(response)}"]
    real_answer = (response.status_code, body_of(response))
    if real_answer == fake_answer:
        return []
    return [f"{rule}: Discord answers {real_answer}, the fake {fake_answer}"]


def message_differences(
    *, name: str, sent: SentMessage, response: httpx.Response
) -> list[str]:
    if not response.is_success:
        return [f"{name}: Discord refuses it: {described(response)}"]
    real = compared_fields(response.json())
    fake = compared_fields(sent.answer) | {"flags": message_to_send(sent)["flags"]}
    return [
        f"{name}: {field}: Discord has {real[field]!r}, the fake {fake[field]!r}"
        for field in fake
        if real[field] != fake[field]
    ]


def compared_fields(answer: Mapping[str, Any]) -> Payload:
    return {
        "content": answer["content"],
        "flags": answer["flags"],
        "components": without_field(components=answer["components"], field="id"),
    }


def without_field(*, components: Sequence[Payload], field: str) -> list[Payload]:
    """The components, nested ones included, without one of their fields."""
    return [
        {
            name: without_field(components=value, field=field)
            if name == "components"
            else value
            for name, value in component.items()
            if name != field
        }
        for component in components
    ]


def message_to_send(sent: SentMessage) -> Payload:
    """The whole message a request left, as a new silent one without its files.

    What an edit's payload leaves out comes from the answer.
    """
    left = {
        "content": sent.answer["content"],
        "components": without_field(components=sent.answer["components"], field="id"),
    } | {
        field: sent.payload[field]
        for field in ("content", "components")
        if field in sent.payload
    }
    return {
        "content": left["content"] or "",
        "components": left["components"] or [],
        "flags": sent.answer["flags"] & ~(EPHEMERAL | LOADING) | SUPPRESS_NOTIFICATIONS,
    }


def named_messages(recorded: Sequence[SentMessage]) -> dict[str, SentMessage]:
    """Every message to send and compare, each once.

    Recorded ones that differ only in custom ids, which are random, are the same.
    """
    accepted = {
        name: SentMessage(
            payload=payload,
            answer={
                "content": kept_content(payload["content"]),
                "components": kept_components(payload.get("components") or []),
                "flags": 0,
            },
        )
        for name, payload in ACCEPTED_MESSAGES.items()
    }
    distinct: dict[str, SentMessage] = {}
    for sent in recorded:
        whole = message_to_send(sent)
        components = without_field(components=whole["components"], field="custom_id")
        key = json.dumps(whole | {"components": components}, sort_keys=True)
        distinct.setdefault(key, sent)
    return accepted | {
        f"recorded message {number} {first_line(sent)!r}": sent
        for number, sent in enumerate(distinct.values(), 1)
    }


def first_line(sent: SentMessage) -> str:
    content: str = sent.answer["content"]
    return content.partition("\n")[0][:60]


def read_recorded_messages(directory: Path) -> list[SentMessage]:
    recorded = [
        SentMessage(**fields)
        for path in sorted(directory.glob("*/messages.json"))
        for fields in json.loads(path.read_text(encoding="utf-8"))
    ]
    if not recorded:
        raise ContractError(f"No recorded messages in {directory}: run make scenarios.")
    return recorded


def stop_on_termination() -> None:
    """Let SIGTERM and SIGHUP stop the running task as asyncio lets Ctrl+C.

    The first one cancels it, the second one waits for nothing.
    """
    task = asyncio.current_task()
    assert task is not None

    def stop() -> None:
        if task.cancelling():
            raise KeyboardInterrupt
        task.cancel()

    for termination in (signal.SIGTERM, signal.SIGHUP):
        asyncio.get_running_loop().add_signal_handler(termination, stop)


async def compare_with_discord(
    *,
    token: SecretStr,
    channel_id: int,
    recorded: Sequence[SentMessage],
    transport: httpx.AsyncBaseTransport | None,
) -> list[str]:
    stop_on_termination()
    async with httpx.AsyncClient(
        base_url=API_URL,
        headers={
            "Authorization": f"Bot {token.get_secret_value()}",
            "User-Agent": USER_AGENT,
        },
        timeout=TIMEOUT_SECONDS,
        transport=transport,
    ) as client:
        return await find_differences(
            client=client, channel_id=channel_id, recorded=recorded
        )


def check_settings(*, settings: ContractSettings) -> int:
    """The exit code; `make discord-contract` asks before it runs the scenarios."""
    if settings.DISCORD_CONTRACT_CHANNEL_ID is not None:
        return AGREES
    print("Set DISCORD_CONTRACT_CHANNEL_ID in .env to a channel the bot may post in.")
    return NO_CHANNEL


def run_contract(
    *,
    settings: ContractSettings,
    artifacts_directory: Path = ARTIFACTS_DIRECTORY,
    transport: httpx.AsyncBaseTransport | None = None,
) -> int:
    """Run the check, print what it found and return the exit code."""
    channel_id = settings.DISCORD_CONTRACT_CHANNEL_ID
    if channel_id is None:
        return check_settings(settings=settings)
    try:
        differences = asyncio.run(
            compare_with_discord(
                token=settings.DISCORD_BOT_TOKEN,
                channel_id=channel_id,
                recorded=read_recorded_messages(artifacts_directory),
                transport=transport,
            )
        )
    except ContractError as error:
        print(error)
        return DIFFERS
    except KeyboardInterrupt, asyncio.CancelledError:
        print("Stopped.")
        return INTERRUPTED
    if differences:
        return DIFFERS
    print("No difference between Discord and the fake.")
    return AGREES


if __name__ == "__main__":
    check = check_settings if sys.argv[1:] == ["--check-settings"] else run_contract
    sys.exit(check(settings=ContractSettings()))
