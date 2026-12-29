"""`make discord-contract`: the fake Discord compared with the real one.

Posts silent messages to one channel over the REST API and deletes each at once. It
cannot reach modals, reply deadlines or double replies, which need a real interaction.

No message is left behind because nothing interrupts a post or its delete: a stop signal
only sets an event, looked at where no message can be in the channel. When Discord itself
does not let a message be deleted, the output says so.
"""

import asyncio
import json
import secrets
import signal
import sys
import time
from collections.abc import Awaitable, Callable, Iterator, Mapping, Sequence
from contextlib import suppress
from itertools import zip_longest
from pathlib import Path
from typing import Any

import httpx
from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from scenarios.harness.discord.rules import (
    ACTION_ROW,
    BUTTON,
    EPHEMERAL,
    FILE,
    IS_COMPONENTS_V2,
    LOADING,
    MAX_BUTTON_LABEL_LENGTH,
    MAX_CONTENT_LENGTH,
    MAX_CUSTOM_ID_LENGTH,
    MAX_OPTION_TEXT_LENGTH,
    MAX_ROW_COMPONENTS,
    MAX_ROWS,
    MAX_SELECT_OPTIONS,
    MAX_SELECT_PLACEHOLDER_LENGTH,
    STRING_SELECT,
    SUPPRESS_NOTIFICATIONS,
    DiscordRefusal,
    attached_filename,
    check_message,
    with_nested,
)
from scenarios.harness.discord.state import (
    RecordedMessage,
    stored_components,
    stored_content,
)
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
# For a delete, and for a post after a lost answer: Discord remembers a nonce for
# "the past few minutes".
MAX_SECONDS_TO_FINISH = 60.0
# Answers that are about the bot or the channel, not about the message.
NOT_ALLOWED_STATUSES = (401, 403, 404)

STOP_SIGNALS = (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_NO_CHANNEL = 2
EXIT_INTERRUPTED = 130

type Payload = dict[str, Any]
type Sleep = Callable[[float], Awaitable[None]]
type Clock = Callable[[], float]


class Nothing:
    """In place of a value that only the other side has."""

    def __repr__(self) -> str:
        return "nothing"


NOTHING = Nothing()


class ContractError(Exception):
    """The check cannot go on. Never holds an httpx error's text, which may quote the
    Authorization header."""


class StoppedError(Exception):
    """The check was stopped, and no message of it is in the channel."""


def say(text: str) -> None:
    """Print, or not: a closed terminal must never keep a message from its delete."""
    with suppress(OSError):
        print(text, flush=True)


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
        "type": BUTTON,
        "style": 2,
        "label": f"button {number}",
        "custom_id": f"button-{number}",
    } | changes


def select(*options: Payload, **changes: Any) -> Payload:
    return {
        "type": STRING_SELECT,
        "custom_id": "select",
        "options": list(options),
    } | changes


def option(number: int = 0, **changes: Any) -> Payload:
    return {"label": f"label {number}", "value": f"value {number}"} | changes


def message(*rows: Sequence[Payload]) -> Payload:
    return {
        "content": "text",
        "components": [{"type": ACTION_ROW, "components": list(row)} for row in rows],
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
    "a layout that shows a file": {
        "content": "",
        "components": [
            {
                "type": FILE,
                "file": {"url": "attachment://trace.txt"},
                "spoiler": False,
            }
        ],
        "flags": IS_COMPONENTS_V2,
    },
}
FILE_CONTENT = b"Sent by make discord-contract"


class RealChannel:
    """Posts to one channel, and deletes only what it has just posted."""

    def __init__(
        self,
        *,
        client: httpx.AsyncClient,
        channel_id: int,
        stop_requested: asyncio.Event,
        sleep: Sleep,
        clock: Clock,
    ) -> None:
        self.__client = client
        self.__channel_path = f"channels/{channel_id}"
        self.__messages_path = f"{self.__channel_path}/messages"
        self.__sleep = sleep
        self.__clock = clock
        self.__stop_requested = stop_requested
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
        self.__raise_if_stopped()

    async def try_message(self, payload: Payload) -> httpx.Response:
        """Discord's answer to the message, which is gone again by then."""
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
        except StoppedError:
            raise
        except Exception:
            say("A message without a known id may be left: look at the channel.")
            raise
        if message_id is None:
            self.__refused += 1
        else:
            self.__posted += 1
            await self.__delete(message_id)
        if response.status_code in NOT_ALLOWED_STATUSES:
            raise ContractError(
                f"Discord does not let the bot post there: {described(response)}"
            )
        self.__raise_if_stopped()
        return response

    async def __delete(self, message_id: str) -> None:
        try:
            response = await self.__request(
                method="DELETE", path=f"{self.__messages_path}/{message_id}"
            )
            # 404: already gone, as after a delete whose answer was lost.
            if not response.is_success and response.status_code != 404:
                raise ContractError(f"Discord refused a delete: {described(response)}")
        except Exception:
            say(f"Message {message_id} may still be in the channel: delete it by hand.")
            raise
        self.__deleted += 1

    async def __request(
        self, *, method: str, path: str, body: Payload | None = None
    ) -> httpx.Response:
        """Ask until Discord answers; not at all, too busy and 5xx are no answers.

        A stop ends the asking while no message can be in the channel. Once one can, only
        time does.
        """
        finish_by = self.__finish_by() if method == "DELETE" else None
        for attempt in range(1, MAX_ATTEMPTS + 1):
            wait_seconds = RETRY_SECONDS
            is_rate_limited = False
            try:
                response = await self.__client.request(
                    method, path, **request_body(body)
                )
            except httpx.RequestError as error:
                problem = type(error).__name__
            else:
                is_rate_limited = response.status_code == 429
                if not is_rate_limited and not response.is_server_error:
                    return response
                problem = f"status {response.status_code}"
                if is_rate_limited:
                    wait_seconds = seconds_to_wait(response)
            if method == "POST" and finish_by is None and not is_rate_limited:
                # The message may have been made all the same.
                finish_by = self.__finish_by()
            if attempt == MAX_ATTEMPTS:
                break
            if finish_by is None:
                await self.__wait_unless_stopped(wait_seconds)
            elif self.__clock() + wait_seconds > finish_by:
                break
            else:
                await self.__sleep(wait_seconds)
        raise ContractError(f"No answer from Discord to a {method}: {problem}")

    async def __wait_unless_stopped(self, seconds: float) -> None:
        """Wait, or raise as soon as a stop is requested."""
        waiting = asyncio.ensure_future(self.__sleep(seconds))
        stopping = asyncio.ensure_future(self.__stop_requested.wait())
        await asyncio.wait({waiting, stopping}, return_when=asyncio.FIRST_COMPLETED)
        waiting.cancel()
        stopping.cancel()
        self.__raise_if_stopped()

    def __raise_if_stopped(self) -> None:
        if self.__stop_requested.is_set():
            raise StoppedError

    def __finish_by(self) -> float:
        return self.__clock() + MAX_SECONDS_TO_FINISH


def request_body(payload: Payload | None) -> dict[str, Any]:
    """The payload as httpx takes it, with a file for each its components name."""
    if payload is None:
        return {}
    filenames = [
        attached_filename(component)
        for component in with_nested(payload.get("components") or [])
        if component["type"] == FILE
    ]
    if not filenames:
        return {"json": payload}
    return {
        "data": {"payload_json": json.dumps(payload)},
        "files": {
            f"files[{number}]": (filename, FILE_CONTENT)
            for number, filename in enumerate(filenames)
        },
    }


def seconds_to_wait(limited: httpx.Response) -> float:
    """What a 429 says; one from in front of Discord may be no JSON."""
    with suppress(ValueError, KeyError, TypeError):
        return float(limited.json()["retry_after"])
    with suppress(ValueError, KeyError):
        return float(limited.headers["Retry-After"])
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
    recorded_messages: Sequence[RecordedMessage],
    stop_requested: asyncio.Event,
    sleep: Sleep = asyncio.sleep,
    clock: Clock = time.monotonic,
) -> list[str]:
    """Where real Discord and the fake disagree, each naming the rule or message.

    Printed as they are found: a run that stops early still shows them.
    """
    channel = RealChannel(
        client=client,
        channel_id=channel_id,
        stop_requested=stop_requested,
        sleep=sleep,
        clock=clock,
    )
    await channel.require_approved()
    differences: list[str] = []

    def report(found: Sequence[str]) -> None:
        for difference in found:
            say(difference)
        differences.extend(found)

    try:
        for rule, payload in REFUSED_MESSAGES.items():
            response = await channel.try_message(payload)
            report(refusal_differences(rule=rule, payload=payload, response=response))
        for name, recorded in named_messages(recorded_messages).items():
            response = await channel.try_message(message_to_send(recorded))
            report(message_differences(name=name, recorded=recorded, response=response))
    finally:
        say(channel.summary)
    return differences


def refusal_differences(
    *, rule: str, payload: Payload, response: httpx.Response
) -> list[str]:
    if response.is_success:
        return [f"{rule}: Discord accepts it"]
    try:
        check_message(payload=payload)
    except DiscordRefusal as refusal:
        fake_answer = (refusal.status, refusal.body)
    else:
        return [f"{rule}: the fake accepts it, Discord answers {described(response)}"]
    real_answer = (response.status_code, body_of(response))
    if real_answer == fake_answer:
        return []
    return [f"{rule}: Discord answers {real_answer}, the fake {fake_answer}"]


def message_differences(
    *, name: str, recorded: RecordedMessage, response: httpx.Response
) -> list[str]:
    if not response.is_success:
        return [f"{name}: Discord refuses it: {described(response)}"]
    real = compared_fields(response.json())
    fake = compared_fields(recorded.answer) | {
        "flags": message_to_send(recorded)["flags"]
    }
    differences = (
        difference_between(path=field, real=real[field], fake=fake[field])
        for field in fake
    )
    return [f"{name}: {difference}" for difference in differences if difference]


def difference_between(*, path: str, real: Any, fake: Any) -> str | None:
    """The first place under the path where the two differ, with both values there."""
    found = list(differing_values(path=path, real=real, fake=fake))
    if not found:
        return None
    first_path, first_real, first_fake = found[0]
    more = f" (and {len(found) - 1} more)" if len(found) > 1 else ""
    return f"{first_path}: Discord has {first_real}, the fake {first_fake}{more}"


def differing_values(
    *, path: str, real: Any, fake: Any
) -> Iterator[tuple[str, str, str]]:
    """Path, Discord's value and the fake's, as deep in lists and objects as can be."""
    if isinstance(real, dict) and isinstance(fake, dict):
        pairs = [
            (f"{path}.{name}", real.get(name, NOTHING), fake.get(name, NOTHING))
            for name in fake | real
        ]
    elif isinstance(real, list) and isinstance(fake, list):
        pairs = [
            (f"{path}[{index}]", *values)
            for index, values in enumerate(zip_longest(real, fake, fillvalue=NOTHING))
        ]
    else:
        if real != fake:
            yield path, repr(real), repr(fake)
        return
    for nested_path, nested_real, nested_fake in pairs:
        yield from differing_values(
            path=nested_path, real=nested_real, fake=nested_fake
        )


def compared_fields(answer: Mapping[str, Any]) -> Payload:
    return {
        "content": answer["content"],
        "flags": answer["flags"],
        "components": [
            with_filenames(component)
            for component in without_field(components=answer["components"], field="id")
        ],
    }


def with_filenames(component: Payload) -> Payload:
    """The component with each file by its name alone.

    Observed 2026-12-29: Discord gives the file an address of its own, and tells its
    size and more.
    """
    if component["type"] == FILE:
        address: str = component["file"]["url"].partition("?")[0]
        return {
            "type": FILE,
            "filename": address.rpartition("/")[2],
            "spoiler": component["spoiler"],
        }
    if "components" not in component:
        return component
    nested = [with_filenames(each) for each in component["components"]]
    return component | {"components": nested}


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


def message_to_send(recorded: RecordedMessage) -> Payload:
    """The whole message a request left, as a new silent one without its files.

    What an edit's payload leaves out comes from the answer.
    """
    message = {
        "content": recorded.answer["content"],
        "components": without_field(
            components=recorded.answer["components"], field="id"
        ),
    } | {
        field: recorded.payload[field]
        for field in ("content", "components")
        if field in recorded.payload
    }
    return {
        "content": message["content"] or "",
        "components": message["components"] or [],
        "flags": recorded.answer["flags"] & ~(EPHEMERAL | LOADING)
        | SUPPRESS_NOTIFICATIONS,
    }


def named_messages(
    recorded_messages: Sequence[RecordedMessage],
) -> dict[str, RecordedMessage]:
    """Every message to send and compare, each once.

    Recorded ones that differ only in custom ids, which are random, are the same.
    """
    accepted = {
        name: RecordedMessage(
            payload=payload,
            answer={
                "content": stored_content(payload["content"]),
                "components": stored_components(payload.get("components") or []),
                "flags": payload.get("flags", 0),
            },
        )
        for name, payload in ACCEPTED_MESSAGES.items()
    }
    distinct: dict[str, RecordedMessage] = {}
    for recorded in recorded_messages:
        whole = message_to_send(recorded)
        components = without_field(components=whole["components"], field="custom_id")
        key = json.dumps(whole | {"components": components}, sort_keys=True)
        distinct.setdefault(key, recorded)
    return accepted | {
        f"recorded message {number} {first_line(recorded)!r}": recorded
        for number, recorded in enumerate(distinct.values(), 1)
    }


def first_line(recorded: RecordedMessage) -> str:
    content: str = recorded.answer["content"]
    return content.partition("\n")[0][:60]


def read_recorded_messages(directory: Path) -> list[RecordedMessage]:
    recorded_messages = [
        RecordedMessage(**fields)
        for path in sorted(directory.glob("*/messages.json"))
        for fields in json.loads(path.read_text(encoding="utf-8"))
    ]
    if not recorded_messages:
        raise ContractError(f"No recorded messages in {directory}: run make scenarios.")
    return recorded_messages


def stop_on_signals() -> asyncio.Event:
    """Set at the first signal. Below `make` and `uv run` one stop arrives several times."""
    stop_requested = asyncio.Event()

    def stop() -> None:
        if not stop_requested.is_set():
            stop_requested.set()
            say("Stopping: a message under way is deleted first.")

    for stop_signal in STOP_SIGNALS:
        asyncio.get_running_loop().add_signal_handler(stop_signal, stop)
    return stop_requested


async def compare_with_discord(
    *,
    token: SecretStr,
    channel_id: int,
    recorded_messages: Sequence[RecordedMessage],
    transport: httpx.AsyncBaseTransport | None,
) -> list[str]:
    stop_requested = stop_on_signals()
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
            client=client,
            channel_id=channel_id,
            recorded_messages=recorded_messages,
            stop_requested=stop_requested,
        )


def check_settings(*, settings: ContractSettings) -> int:
    """The exit code; `make discord-contract` asks before it runs the scenarios."""
    if settings.DISCORD_CONTRACT_CHANNEL_ID is not None:
        return EXIT_OK
    say("Set DISCORD_CONTRACT_CHANNEL_ID in .env to a channel the bot may post in.")
    return EXIT_NO_CHANNEL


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
                recorded_messages=read_recorded_messages(artifacts_directory),
                transport=transport,
            )
        )
    except ContractError as error:
        say(str(error))
        return EXIT_FAILED
    except KeyboardInterrupt, StoppedError:
        say("Stopped.")
        return EXIT_INTERRUPTED
    if differences:
        return EXIT_FAILED
    say("No difference between Discord and the fake.")
    return EXIT_OK


if __name__ == "__main__":
    check = check_settings if sys.argv[1:] == ["--check-settings"] else run_contract
    sys.exit(check(settings=ContractSettings()))
