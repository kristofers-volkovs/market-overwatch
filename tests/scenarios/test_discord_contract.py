"""`make discord-contract` with `httpx.MockTransport` playing real Discord."""

import asyncio
import errno
import io
import json
import signal
from collections.abc import Awaitable, Callable, Sequence
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr

from scenarios import discord_contract
from scenarios.discord_contract import (
    ACCEPTED_MESSAGES,
    API_URL,
    MAX_ATTEMPTS,
    REFUSED_MESSAGES,
    ContractError,
    ContractSettings,
    check_settings,
    difference_between,
    find_differences,
    run_contract,
)
from scenarios.harness.discord.rules import (
    EPHEMERAL,
    FILE,
    LOADING,
    SUPPRESS_EMBEDS,
    SUPPRESS_NOTIFICATIONS,
    DiscordRefusal,
    attached_filename,
    check_message,
)
from scenarios.harness.discord.state import (
    RecordedMessage,
    stored_components,
    stored_content,
)
from scenarios.harness.steps import write_recorded_messages

CONTRACT_CHANNEL_ID = 700
TOKEN = "secret-token"
TOO_LONG = b"x" * 2001
CHANNEL_PATH = f"/api/v10/channels/{CONTRACT_CHANNEL_ID}"
MESSAGES_PATH = f"{CHANNEL_PATH}/messages"
UNKNOWN_MESSAGE = {"code": 10008, "message": "Unknown Message"}

type Answer = httpx.Response | Awaitable[httpx.Response] | None


def contract_settings(
    channel_id: int | None = CONTRACT_CHANNEL_ID,
) -> ContractSettings:
    return ContractSettings(
        _env_file=None,
        DISCORD_BOT_TOKEN=SecretStr(TOKEN),
        DISCORD_CONTRACT_CHANNEL_ID=channel_id,
    )


def sent_payload(request: httpx.Request) -> dict[str, Any]:
    """The JSON of a message, which comes as a form when files are with it."""
    body = request.content
    if request.headers["content-type"].startswith("multipart/form-data"):
        body = body.partition(b'name="payload_json"\r\n\r\n')[2].partition(b"\r\n")[0]
        assert b'filename="trace.txt"' in request.content
    payload: dict[str, Any] = json.loads(body)
    return payload


class MockDiscordApi:
    """Agrees with the fake, unless `interfere` answers a request first."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.posts: list[dict[str, Any]] = []
        self.in_channel: dict[str, dict[str, Any]] = {}
        self.deleted: list[str] = []
        self.waits: list[float] = []
        self.seconds_in_requests = 0.0
        self.interfere: Callable[[httpx.Request], Answer] = lambda _request: None
        self.transport = httpx.MockTransport(self.__handle)

    async def sleep(self, seconds: float) -> None:
        self.waits.append(seconds)

    def clock(self) -> float:
        return sum(self.waits) + self.seconds_in_requests

    async def differences(self, *recorded_messages: RecordedMessage) -> list[str]:
        async with httpx.AsyncClient(
            base_url=API_URL, transport=self.transport
        ) as client:
            return await find_differences(
                client=client,
                channel_id=CONTRACT_CHANNEL_ID,
                recorded_messages=recorded_messages,
                stop_requested=asyncio.Event(),
                sleep=self.sleep,
                clock=self.clock,
            )

    def run_command(self, artifacts: Path) -> int:
        """The exit code of `make discord-contract` after a run that left these."""
        return run_contract(
            settings=contract_settings(),
            artifacts_directory=artifacts,
            transport=self.transport,
        )

    def posts_with(self, content: str) -> list[dict[str, Any]]:
        return [post for post in self.posts if post["content"] == content]

    async def __handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        answer = self.interfere(request)
        if isinstance(answer, Awaitable):
            answer = await answer
        return answer or self.answer(request)

    def answer(self, request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == CHANNEL_PATH:
            return httpx.Response(
                200, json={"id": str(CONTRACT_CHANNEL_ID), "name": "x-spam-1"}
            )
        if request.method == "POST" and request.url.path == MESSAGES_PATH:
            return self.__post(sent_payload(request))
        message_id = request.url.path.removeprefix(f"{MESSAGES_PATH}/")
        assert request.method == "DELETE"
        if self.in_channel.pop(message_id, None) is None:
            return httpx.Response(404, json=UNKNOWN_MESSAGE)
        self.deleted.append(message_id)
        return httpx.Response(204)

    def __post(self, payload: dict[str, Any]) -> httpx.Response:
        self.posts.append(payload)
        for message in self.in_channel.values():
            if payload.get("enforce_nonce") and message["nonce"] == payload["nonce"]:
                return httpx.Response(200, json=message)
        try:
            check_message(
                payload=payload,
                filenames=[
                    attached_filename(component)
                    for component in payload.get("components") or []
                    if component["type"] == FILE
                ],
            )
        except DiscordRefusal as refusal:
            return httpx.Response(refusal.status, json=refusal.body)
        return httpx.Response(200, json=self.store(payload))

    def store(self, payload: dict[str, Any]) -> dict[str, Any]:
        message = {
            "id": str(9000 + len(self.requests)),
            "content": stored_content(payload["content"]),
            "components": stored_components(payload.get("components") or []),
            "flags": payload["flags"],
            "nonce": payload["nonce"],
        }
        self.in_channel[message["id"]] = message
        return message


@pytest.fixture
def discord_api() -> MockDiscordApi:
    return MockDiscordApi()


@pytest.fixture
def artifacts(tmp_path: Path) -> Path:
    """What a run of the scenarios left: one message of one scenario."""
    scenario = tmp_path / "test_ping"
    scenario.mkdir()
    write_recorded_messages(directory=scenario, messages=[recorded("Pong!")])
    return tmp_path


def always(
    answer: httpx.Response | Exception, *, method: str = "POST", containing: bytes = b""
) -> Callable[[httpx.Request], httpx.Response | None]:
    """Interfere with every request of the method that contains this, and no other."""

    def interfere(request: httpx.Request) -> httpx.Response | None:
        if request.method != method or containing not in request.content:
            return None
        if isinstance(answer, Exception):
            raise answer
        return answer

    return interfere


async def stop_during_the_request(stop_signal: signal.Signals) -> None:
    """Raise the signal, and let it arrive on its own before the answer does."""
    signal.raise_signal(stop_signal)
    for _ in range(10):
        await asyncio.sleep(0)


def button(**changes: Any) -> dict[str, Any]:
    return {
        "type": 2,
        "style": 2,
        "label": "Start",
        "custom_id": "start",
        "disabled": False,
    } | changes


def row(*components: dict[str, Any]) -> dict[str, Any]:
    return {"type": 1, "components": list(components)}


def answer_of(
    *, content: str, components: Sequence[dict[str, Any]] = (), flags: int = 0
) -> dict[str, Any]:
    return {
        "id": "1",
        "content": content,
        "components": stored_components(components),
        "flags": flags,
    }


def recorded(
    content: str, *components: dict[str, Any], flags: int = 0, **payload: Any
) -> RecordedMessage:
    """A new message as the fake recorded it."""
    return RecordedMessage(
        payload={"content": content, "components": list(components), "flags": flags}
        | payload,
        answer=answer_of(content=content, components=components, flags=flags),
    )


async def test_agreement_reports_nothing(discord_api: MockDiscordApi) -> None:
    assert (
        await discord_api.differences(
            recorded("Pong!"), recorded("Pick", row(button()))
        )
        == []
    )
    assert len(discord_api.posts) == len(REFUSED_MESSAGES) + len(ACCEPTED_MESSAGES) + 2
    assert len(discord_api.deleted) == len(ACCEPTED_MESSAGES) + 2
    assert discord_api.in_channel == {}


async def test_counts_what_it_posted_and_deleted(
    discord_api: MockDiscordApi, capsys: pytest.CaptureFixture[str]
) -> None:
    await discord_api.differences(recorded("Pong!"))
    refused = len(REFUSED_MESSAGES)
    posted = len(ACCEPTED_MESSAGES) + 1
    assert capsys.readouterr().out == (
        f"Sent {refused + posted} messages: {refused} refused,"
        f" {posted} posted, {posted} deleted.\n"
    )


async def test_different_error_names_the_rule(discord_api: MockDiscordApi) -> None:
    discord_api.interfere = always(
        httpx.Response(400, json={"code": 1, "message": "Other"}), containing=TOO_LONG
    )
    [difference] = await discord_api.differences()
    assert difference.startswith("content over 2000: ")
    assert "Other" in difference
    assert "BASE_TYPE_MAX_LENGTH" in difference


async def test_accepted_bad_message_is_deleted_and_reported(
    discord_api: MockDiscordApi,
) -> None:
    def accept_long_content(request: httpx.Request) -> httpx.Response | None:
        if TOO_LONG not in request.content:
            return None
        return httpx.Response(200, json=discord_api.store(json.loads(request.content)))

    discord_api.interfere = accept_long_content
    assert await discord_api.differences() == ["content over 2000: Discord accepts it"]
    assert len(discord_api.deleted) == len(ACCEPTED_MESSAGES) + 1
    assert discord_api.in_channel == {}


async def test_recorded_message_is_sent_silently_and_deleted(
    discord_api: MockDiscordApi,
) -> None:
    message = recorded(
        "Pong!",
        row(button()),
        flags=SUPPRESS_EMBEDS | EPHEMERAL | LOADING,
        attachments=[{"id": 0, "filename": "ads.csv"}],
    )
    assert await discord_api.differences(message) == []
    [post] = discord_api.posts_with("Pong!")
    del post["nonce"]
    assert post == {
        "content": "Pong!",
        "components": [row(button())],
        "flags": SUPPRESS_EMBEDS | SUPPRESS_NOTIFICATIONS,
        "allowed_mentions": {"parse": []},
        "enforce_nonce": True,
    }
    assert discord_api.in_channel == {}


async def test_a_file_is_compared_by_its_name(discord_api: MockDiscordApi) -> None:
    def served_as(filename: str) -> Callable[[httpx.Request], Answer]:
        def answer(request: httpx.Request) -> Answer:
            if b"files[0]" not in request.content:
                return None
            component = {
                "type": FILE,
                "file": {"url": f"https://cdn.x/1/2/{filename}?ex=1", "width": None},
                "spoiler": False,
                "size": 9,
            }
            message = discord_api.store(sent_payload(request))
            return httpx.Response(200, json=message | {"components": [component]})

        return answer

    discord_api.interfere = served_as("trace.txt")
    assert await discord_api.differences() == []
    discord_api.interfere = served_as("other.txt")
    [difference] = await discord_api.differences()
    assert "Discord has 'other.txt', the fake 'trace.txt'" in difference


async def test_every_message_is_silent_and_mentions_nobody(
    discord_api: MockDiscordApi,
) -> None:
    await discord_api.differences(recorded("Pong!"))
    assert all(post["flags"] & SUPPRESS_NOTIFICATIONS for post in discord_api.posts)
    assert all(post["allowed_mentions"] == {"parse": []} for post in discord_api.posts)


async def test_what_an_edit_leaves_out_comes_from_its_answer(
    discord_api: MockDiscordApi,
) -> None:
    rows = [row(button())]
    only_components = RecordedMessage(
        payload={"components": rows},
        answer=answer_of(content="Kept text", components=rows, flags=EPHEMERAL),
    )
    only_content = RecordedMessage(
        payload={"content": "New text"},
        answer=answer_of(content="New text", components=rows),
    )
    cleared = RecordedMessage(
        payload={"content": "Removed", "components": None},
        answer=answer_of(content="Removed"),
    )
    assert await discord_api.differences(only_components, only_content, cleared) == []
    [components_post] = discord_api.posts_with("Kept text")
    assert components_post["components"] == rows
    [content_post] = discord_api.posts_with("New text")
    [sent_row] = content_post["components"]
    assert "id" not in sent_row
    assert "id" not in sent_row["components"][0]
    [cleared_post] = discord_api.posts_with("Removed")
    assert cleared_post["components"] == []


async def test_same_message_is_sent_once(discord_api: MockDiscordApi) -> None:
    await discord_api.differences(
        recorded("Pick", row(button(custom_id="a"))),
        recorded("Pick", row(button(custom_id="b"))),
        recorded("Pick", row(button(custom_id="b", label="Stop"))),
    )
    assert len(discord_api.posts_with("Pick")) == 2


async def test_different_answer_names_the_message_and_the_path(
    discord_api: MockDiscordApi,
) -> None:
    def leave_out_style(request: httpx.Request) -> httpx.Response | None:
        if b"Pick" not in request.content:
            return None
        message = discord_api.store(json.loads(request.content))
        del message["components"][0]["components"][0]["style"]
        return httpx.Response(200, json=message)

    discord_api.interfere = leave_out_style
    assert await discord_api.differences(recorded("Pick\none", row(button()))) == [
        "recorded message 1 'Pick': components[0].components[0].style:"
        " Discord has nothing, the fake 2"
    ]


@pytest.mark.parametrize(
    ("real", "fake", "told"),
    [
        pytest.param("a", "b", "content: Discord has 'a', the fake 'b'", id="value"),
        pytest.param(
            [{"x": 1}, {"x": 3}, {"y": 4}],
            [{"x": 1}, {"x": 2}],
            "content[1].x: Discord has 3, the fake 2 (and 1 more)",
            id="first of several",
        ),
        pytest.param(
            [1, 2], [1], "content[1]: Discord has 2, the fake nothing", id="longer"
        ),
        pytest.param(
            {"x": None}, {}, "content.x: Discord has None, the fake nothing", id="null"
        ),
        pytest.param([], None, "content: Discord has [], the fake None", id="kinds"),
        pytest.param([{"x": 1}], [{"x": 1}], None, id="equal"),
    ],
)
def test_difference_names_the_path(real: Any, fake: Any, told: str | None) -> None:
    assert difference_between(path="content", real=real, fake=fake) == told


async def test_refused_recorded_message_is_a_difference(
    discord_api: MockDiscordApi,
) -> None:
    discord_api.interfere = always(
        httpx.Response(400, json={"code": 7, "message": "No"}), containing=b"Pong!"
    )
    [difference] = await discord_api.differences(recorded("Pong!"))
    assert difference.startswith("recorded message 1 'Pong!': Discord refuses it: 400")


async def test_message_is_deleted_when_comparing_raises(
    discord_api: MockDiscordApi, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(**_arguments: Any) -> list[str]:
        raise RuntimeError("comparing failed")

    monkeypatch.setattr(discord_contract, "message_differences", fail)
    with pytest.raises(RuntimeError, match="comparing failed"):
        await discord_api.differences(recorded("Pong!"))
    assert len(discord_api.deleted) == 1
    assert discord_api.in_channel == {}


async def test_failed_delete_prints_the_message_id(
    discord_api: MockDiscordApi, capsys: pytest.CaptureFixture[str]
) -> None:
    discord_api.interfere = always(
        httpx.Response(403, json={"code": 50013, "message": "Missing"}), method="DELETE"
    )
    with pytest.raises(ContractError, match="403"):
        await discord_api.differences(recorded("Pong!"))
    # Nothing more is posted once a message could not be deleted.
    [message_id] = discord_api.in_channel
    assert f"Message {message_id} may still be in the channel" in (
        capsys.readouterr().out
    )


async def test_waits_as_long_as_a_429_says(discord_api: MockDiscordApi) -> None:
    told_to_wait = {"POST": 1.5, "DELETE": 0.25}

    def limit_the_first(request: httpx.Request) -> httpx.Response | None:
        if (seconds := told_to_wait.pop(request.method, None)) is None:
            return None
        return httpx.Response(429, json={"retry_after": seconds, "global": False})

    discord_api.interfere = limit_the_first
    assert await discord_api.differences(recorded("Pong!")) == []
    assert discord_api.waits == [1.5, 0.25]
    assert discord_api.in_channel == {}


async def test_deletes_only_ids_it_was_given(discord_api: MockDiscordApi) -> None:
    message = recorded("Pong!")
    # Someone else's, with the id the fake gave the recorded message.
    foreign_id = message.answer["id"]
    foreign = {"id": foreign_id, "content": "Pong!", "nonce": "other"}
    discord_api.in_channel[foreign_id] = foreign
    await discord_api.differences(message, recorded("Pick", row(button())))
    assert len(discord_api.deleted) == len(ACCEPTED_MESSAGES) + 2
    asked_to_delete = [
        request.url.path.removeprefix(f"{MESSAGES_PATH}/")
        for request in discord_api.requests
        if request.method == "DELETE"
    ]
    assert asked_to_delete == discord_api.deleted
    assert discord_api.in_channel == {foreign_id: foreign}


async def test_lost_answer_to_a_post_still_deletes_the_message(
    discord_api: MockDiscordApi,
) -> None:
    """The same nonce again: Discord answers with the message it already has."""
    lost: list[httpx.Response] = []

    def lose_the_answer(request: httpx.Request) -> httpx.Response | None:
        if b"Pong!" in request.content and not lost:
            lost.append(discord_api.answer(request))
            raise httpx.ReadTimeout("too slow")
        return None

    discord_api.interfere = lose_the_answer
    assert await discord_api.differences(recorded("Pong!")) == []
    assert lost[0].json()["id"] in discord_api.deleted
    assert discord_api.in_channel == {}


async def test_answer_that_stays_lost_says_a_message_may_be_left(
    discord_api: MockDiscordApi, capsys: pytest.CaptureFixture[str]
) -> None:
    discord_api.interfere = always(httpx.ReadError("gone"))
    with pytest.raises(ContractError, match="ReadError"):
        await discord_api.differences()
    assert [request.method for request in discord_api.requests] == [
        "GET",
        *["POST"] * MAX_ATTEMPTS,
    ]
    assert "A message without a known id may be left" in capsys.readouterr().out


async def test_network_error_at_the_delete_is_tried_again(
    discord_api: MockDiscordApi,
) -> None:
    lost: list[str] = []

    def lose_the_answer(request: httpx.Request) -> httpx.Response | None:
        if request.method == "DELETE" and not lost:
            discord_api.answer(request)
            lost.append(request.url.path)
            raise httpx.ReadError("gone")
        return None

    discord_api.interfere = lose_the_answer
    # The second try is answered 404: the first one did delete it.
    assert await discord_api.differences(recorded("Pong!")) == []
    assert discord_api.in_channel == {}


async def test_network_error_that_stays_prints_the_message_id(
    discord_api: MockDiscordApi, capsys: pytest.CaptureFixture[str]
) -> None:
    discord_api.interfere = always(httpx.ConnectError("gone"), method="DELETE")
    with pytest.raises(ContractError, match="ConnectError"):
        await discord_api.differences()
    [message_id] = discord_api.in_channel
    assert f"Message {message_id} may still be in the channel" in (
        capsys.readouterr().out
    )


@pytest.mark.parametrize("status", [401, 403, 404])
async def test_stops_when_the_bot_may_not_post(
    discord_api: MockDiscordApi, status: int
) -> None:
    discord_api.interfere = always(
        httpx.Response(status, json={"message": "Missing Access"})
    )
    with pytest.raises(ContractError, match=f"{status}.*Missing Access"):
        await discord_api.differences()
    assert [request.method for request in discord_api.requests] == ["GET", "POST"]


class BrokenOutput(io.StringIO):
    """What a closed terminal leaves: every write fails."""

    def write(self, _text: str) -> int:
        raise OSError(errno.EIO, "Input/output error")


@pytest.mark.parametrize("output_is_broken", [False, True])
@pytest.mark.parametrize(
    "stop_signals",
    [
        pytest.param([signal.SIGINT] * 2, id="SIGINT twice"),
        pytest.param([signal.SIGTERM] * 2, id="SIGTERM twice"),
        pytest.param([signal.SIGHUP] * 2, id="SIGHUP twice"),
        pytest.param([signal.SIGHUP] * 4, id="SIGHUP four times"),
        pytest.param([signal.SIGHUP, signal.SIGTERM, signal.SIGINT], id="one of each"),
    ],
)
@pytest.mark.parametrize("method", ["POST", "DELETE"])
def test_repeated_signals_still_let_the_message_be_deleted(
    *,
    discord_api: MockDiscordApi,
    artifacts: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    method: str,
    stop_signals: list[signal.Signals],
    output_is_broken: bool,
) -> None:
    stopped_at: list[str] = []

    async def answer_late(request: httpx.Request) -> httpx.Response:
        for stop_signal in stop_signals:
            await stop_during_the_request(stop_signal)
        return discord_api.answer(request)

    def stop(request: httpx.Request) -> Answer:
        is_accepted = b"Pong!" in request.content or method == "DELETE"
        if stopped_at or request.method != method or not is_accepted:
            return None
        stopped_at.append(method)
        return answer_late(request)

    discord_api.interfere = stop
    if output_is_broken:
        monkeypatch.setattr("sys.stdout", BrokenOutput())
    exit_code = discord_api.run_command(artifacts)
    assert exit_code == 130
    assert stopped_at == [method]
    assert discord_api.in_channel == {}
    assert discord_api.deleted
    assert discord_api.requests[-1].method == "DELETE"
    if not output_is_broken:
        output = capsys.readouterr().out
        assert output.count("Stopping") == 1
        assert "Stopped." in output


@pytest.mark.parametrize(
    "stopped_in_the_post",
    [
        pytest.param(True, id="before the 429"),
        pytest.param(False, id="after the 429"),
    ],
)
def test_stopped_around_a_429_posts_nothing_more(
    *,
    discord_api: MockDiscordApi,
    artifacts: Path,
    capsys: pytest.CaptureFixture[str],
    stopped_in_the_post: bool,
) -> None:
    async def limit_and_stop() -> httpx.Response:
        if stopped_in_the_post:
            await stop_during_the_request(signal.SIGTERM)
        else:
            asyncio.get_running_loop().call_later(
                0.01, signal.raise_signal, signal.SIGTERM
            )
        return httpx.Response(429, json={"retry_after": 0.5})

    discord_api.interfere = lambda request: (
        limit_and_stop() if request.method == "POST" else None
    )
    exit_code = discord_api.run_command(artifacts)
    assert exit_code == 130
    assert [request.method for request in discord_api.requests] == ["GET", "POST"]
    assert "may be left" not in capsys.readouterr().out


def test_broken_output_does_not_stop_the_check(
    *,
    discord_api: MockDiscordApi,
    artifacts: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("sys.stdout", BrokenOutput())
    exit_code = discord_api.run_command(artifacts)
    assert exit_code == 0
    assert discord_api.in_channel == {}


def test_command_agrees(
    *,
    discord_api: MockDiscordApi,
    artifacts: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    exit_code = discord_api.run_command(artifacts)
    assert exit_code == 0
    assert len(discord_api.posts_with("Pong!")) == 1
    assert "No difference" in capsys.readouterr().out


def test_command_prints_differences(
    *,
    discord_api: MockDiscordApi,
    artifacts: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    discord_api.interfere = always(
        httpx.Response(400, json={"code": 7, "message": "No"})
    )
    exit_code = discord_api.run_command(artifacts)
    assert exit_code == 1
    output = capsys.readouterr().out
    assert all(f"{rule}: " in output for rule in REFUSED_MESSAGES)
    assert "recorded message 1 'Pong!': " in output


def test_token_goes_to_discord_only_and_is_never_printed(
    *,
    discord_api: MockDiscordApi,
    artifacts: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(discord_contract, "RETRY_SECONDS", 0.0)
    # As h11 words it when a token holds a line break.
    discord_api.interfere = always(
        httpx.LocalProtocolError(f"Illegal header value b'Bot {TOKEN}'")
    )
    exit_code = discord_api.run_command(artifacts)
    assert exit_code == 1
    captured = capsys.readouterr()
    assert "LocalProtocolError" in captured.out
    assert TOKEN not in captured.out + captured.err
    for request in discord_api.requests:
        assert request.url.host == "discord.com"
        assert request.url.scheme == "https"
        assert request.headers["Authorization"] == f"Bot {TOKEN}"
        assert TOKEN not in str(request.url) + request.content.decode()


def test_channel_id_left_out(capsys: pytest.CaptureFixture[str]) -> None:
    for check in (run_contract, check_settings):
        assert check(settings=contract_settings(channel_id=None)) == 2
        assert capsys.readouterr().out == (
            "Set DISCORD_CONTRACT_CHANNEL_ID in .env"
            " to a channel the bot may post in.\n"
        )


def test_channel_id_given() -> None:
    assert check_settings(settings=contract_settings()) == 0


def test_nothing_recorded(
    *,
    discord_api: MockDiscordApi,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    exit_code = discord_api.run_command(tmp_path)
    assert exit_code == 1
    assert "make scenarios" in capsys.readouterr().out
    assert discord_api.requests == []


@pytest.mark.parametrize(
    "answer",
    [
        pytest.param((200, {"name": "general"}), id="another channel"),
        pytest.param((200, {"name": "spam-1-archive"}), id="spam-1 not at the end"),
        pytest.param((200, {"id": "700"}), id="no name"),
        pytest.param((403, {"message": "Missing Access"}), id="403"),
        pytest.param((404, {"message": "Unknown Channel"}), id="404"),
    ],
)
def test_posts_nothing_outside_the_approved_channel(
    *,
    discord_api: MockDiscordApi,
    artifacts: Path,
    capsys: pytest.CaptureFixture[str],
    answer: tuple[int, dict[str, Any]],
) -> None:
    status, body = answer
    discord_api.interfere = lambda _request: httpx.Response(status, json=body)
    exit_code = discord_api.run_command(artifacts)
    assert exit_code == 1
    assert [request.method for request in discord_api.requests] == ["GET"]
    said = "spam-1" if status == 200 else body["message"]
    assert said in capsys.readouterr().out


async def test_long_wait_after_a_lost_answer_stops(
    discord_api: MockDiscordApi, capsys: pytest.CaptureFixture[str]
) -> None:
    """Discord may have forgotten the nonce by then, and would post a second message."""
    posts: list[httpx.Request] = []

    def lose_then_limit(request: httpx.Request) -> httpx.Response | None:
        if request.method != "POST":
            return None
        posts.append(request)
        if len(posts) == 1:
            raise httpx.ReadTimeout("too slow")
        # Neither wait is long, both together are.
        return httpx.Response(429, json={"retry_after": 40.0})

    discord_api.interfere = lose_then_limit
    with pytest.raises(ContractError, match="429"):
        await discord_api.differences()
    assert len(posts) == 3
    assert discord_api.waits == [1.0, 40.0]
    assert "A message without a known id may be left" in capsys.readouterr().out


async def test_time_in_requests_counts_after_a_lost_answer(
    discord_api: MockDiscordApi,
) -> None:
    posts: list[httpx.Request] = []

    def lose_slowly(request: httpx.Request) -> httpx.Response | None:
        if request.method != "POST":
            return None
        posts.append(request)
        discord_api.seconds_in_requests += 35.0
        raise httpx.ReadTimeout("too slow")

    discord_api.interfere = lose_slowly
    with pytest.raises(ContractError, match="ReadTimeout"):
        await discord_api.differences()
    # 36 seconds after the first answer was lost, then 72.
    assert len(posts) == 3


async def test_long_wait_at_a_delete_prints_the_message_id(
    discord_api: MockDiscordApi, capsys: pytest.CaptureFixture[str]
) -> None:
    discord_api.interfere = always(
        httpx.Response(429, json={"retry_after": 3600.0}), method="DELETE"
    )
    with pytest.raises(ContractError, match="429"):
        await discord_api.differences()
    [message_id] = discord_api.in_channel
    assert f"Message {message_id} may still be in the channel" in (
        capsys.readouterr().out
    )
    assert discord_api.waits == []


async def test_long_wait_without_a_lost_answer_is_waited_out(
    discord_api: MockDiscordApi,
) -> None:
    told_to_wait = [300.0]

    def limit_the_first(request: httpx.Request) -> httpx.Response | None:
        if request.method != "POST" or not told_to_wait:
            return None
        return httpx.Response(429, json={"retry_after": told_to_wait.pop()})

    discord_api.interfere = limit_the_first
    assert await discord_api.differences() == []
    assert discord_api.waits == [300.0]


@pytest.mark.parametrize(
    ("headers", "seconds"),
    [
        pytest.param({}, 1.0, id="no header"),
        pytest.param({"Retry-After": "7"}, 7.0, id="seconds"),
        pytest.param(
            {"Retry-After": "Thu, 24 Dec 2026 12:00:00 GMT"}, 1.0, id="a date"
        ),
    ],
)
async def test_429_without_json_is_tried_again(
    *, discord_api: MockDiscordApi, headers: dict[str, str], seconds: float
) -> None:
    limited: list[httpx.Request] = []

    def limit_the_first(request: httpx.Request) -> httpx.Response | None:
        if limited:
            return None
        limited.append(request)
        return httpx.Response(429, text="<html>Slow down</html>", headers=headers)

    discord_api.interfere = limit_the_first
    assert await discord_api.differences() == []
    assert discord_api.waits == [seconds]


async def test_refusal_without_json_is_a_difference(
    discord_api: MockDiscordApi,
) -> None:
    discord_api.interfere = always(
        httpx.Response(400, text="<html>Bad request</html>"), containing=TOO_LONG
    )
    [difference] = await discord_api.differences()
    assert difference.startswith("content over 2000: ")
    assert "<html>Bad request</html>" in difference


async def test_differences_found_before_it_stops_are_printed(
    discord_api: MockDiscordApi, capsys: pytest.CaptureFixture[str]
) -> None:
    posts: list[httpx.Request] = []

    def differ_then_forbid(request: httpx.Request) -> httpx.Response | None:
        if request.method != "POST":
            return None
        posts.append(request)
        status = 400 if len(posts) == 1 else 403
        return httpx.Response(status, json={"message": "Other"})

    discord_api.interfere = differ_then_forbid
    with pytest.raises(ContractError, match="403"):
        await discord_api.differences()
    assert "content over 2000: " in capsys.readouterr().out
