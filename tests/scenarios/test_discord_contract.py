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
from scenarios.harness.discord.rules import DiscordRefusal, check_message
from scenarios.harness.discord.state import SentMessage, kept_components, kept_content
from scenarios.harness.steps import write_messages

CHANNEL_ID = 700
TOKEN = "secret-token"
CHANNEL_PATH = f"/api/v10/channels/{CHANNEL_ID}"
MESSAGES_PATH = f"{CHANNEL_PATH}/messages"
SILENT = 4096
UNKNOWN_MESSAGE = {"code": 10008, "message": "Unknown Message"}

type Answer = httpx.Response | Awaitable[httpx.Response] | None


class RealDiscord:
    """Agrees with the fake, unless `interfere` answers a request first."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.posts: list[dict[str, Any]] = []
        self.in_channel: dict[str, dict[str, Any]] = {}
        self.deleted: list[str] = []
        self.given_ids: set[str] = set()
        self.waits: list[float] = []
        self.seconds_in_requests = 0.0
        self.interfere: Callable[[httpx.Request], Answer] = lambda _request: None
        self.transport = httpx.MockTransport(self.__handle)

    async def sleep(self, seconds: float) -> None:
        self.waits.append(seconds)

    def clock(self) -> float:
        return sum(self.waits) + self.seconds_in_requests

    async def differences(self, *recorded: SentMessage) -> list[str]:
        async with httpx.AsyncClient(
            base_url=API_URL, transport=self.transport
        ) as client:
            return await find_differences(
                client=client,
                channel_id=CHANNEL_ID,
                recorded=recorded,
                stop_requested=asyncio.Event(),
                sleep=self.sleep,
                clock=self.clock,
            )

    async def __handle(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        answer = self.interfere(request)
        if isinstance(answer, Awaitable):
            answer = await answer
        response = answer or self.answer(request)
        if request.method == "POST" and response.is_success:
            self.given_ids.add(response.json()["id"])
        return response

    def answer(self, request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path == CHANNEL_PATH:
            return httpx.Response(200, json={"id": str(CHANNEL_ID), "name": "x-spam-1"})
        if request.method == "POST" and request.url.path == MESSAGES_PATH:
            return self.__post(json.loads(request.content))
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
            check_message(payload=payload, has_files=False)
        except DiscordRefusal as refusal:
            return httpx.Response(refusal.status, json=refusal.body)
        return httpx.Response(200, json=self.keep(payload))

    def keep(self, payload: dict[str, Any]) -> dict[str, Any]:
        message = {
            "id": str(9000 + len(self.requests)),
            "content": kept_content(payload["content"]),
            "components": kept_components(payload.get("components") or []),
            "flags": payload["flags"],
            "nonce": payload["nonce"],
        }
        self.in_channel[message["id"]] = message
        return message


@pytest.fixture
def discord() -> RealDiscord:
    return RealDiscord()


@pytest.fixture
def settings() -> ContractSettings:
    return ContractSettings(
        _env_file=None,
        DISCORD_BOT_TOKEN=SecretStr(TOKEN),
        DISCORD_CONTRACT_CHANNEL_ID=CHANNEL_ID,
    )


@pytest.fixture
def artifacts(tmp_path: Path) -> Path:
    """What a run of the scenarios left: one message of one scenario."""
    scenario = tmp_path / "test_ping"
    scenario.mkdir()
    write_messages(directory=scenario, sent_messages=[sent("Pong!")])
    return tmp_path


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
        "components": kept_components(components),
        "flags": flags,
    }


def sent(
    content: str, *components: dict[str, Any], flags: int = 0, **payload: Any
) -> SentMessage:
    """A new message as the fake recorded it."""
    return SentMessage(
        payload={"content": content, "components": list(components), "flags": flags}
        | payload,
        answer=answer_of(content=content, components=components, flags=flags),
    )


def posts_of(*, discord: RealDiscord, content: str) -> list[dict[str, Any]]:
    return [post for post in discord.posts if post["content"] == content]


async def test_agreement_reports_nothing(discord: RealDiscord) -> None:
    assert await discord.differences(sent("Pong!"), sent("Pick", row(button()))) == []
    assert len(discord.posts) == len(REFUSED_MESSAGES) + len(ACCEPTED_MESSAGES) + 2
    assert len(discord.deleted) == len(ACCEPTED_MESSAGES) + 2
    assert discord.in_channel == {}


async def test_counts_what_it_posted_and_deleted(
    discord: RealDiscord, capsys: pytest.CaptureFixture[str]
) -> None:
    await discord.differences(sent("Pong!"))
    refused = len(REFUSED_MESSAGES)
    posted = len(ACCEPTED_MESSAGES) + 1
    assert capsys.readouterr().out == (
        f"Sent {refused + posted} messages: {refused} refused,"
        f" {posted} posted, {posted} deleted.\n"
    )


@pytest.mark.parametrize("rule", REFUSED_MESSAGES)
def test_the_fake_refuses_every_refused_message(rule: str) -> None:
    with pytest.raises(DiscordRefusal):
        check_message(payload=REFUSED_MESSAGES[rule], has_files=False)


async def test_different_error_names_the_rule(discord: RealDiscord) -> None:
    def refuse_differently(request: httpx.Request) -> httpx.Response | None:
        if b"x" * 2001 not in request.content:
            return None
        return httpx.Response(400, json={"code": 1, "message": "Other"})

    discord.interfere = refuse_differently
    [difference] = await discord.differences()
    assert difference.startswith("content over 2000: ")
    assert "Other" in difference
    assert "BASE_TYPE_MAX_LENGTH" in difference


async def test_accepted_bad_message_is_deleted_and_reported(
    discord: RealDiscord,
) -> None:
    def accept_long_content(request: httpx.Request) -> httpx.Response | None:
        if b"x" * 2001 not in request.content:
            return None
        return httpx.Response(200, json=discord.keep(json.loads(request.content)))

    discord.interfere = accept_long_content
    assert await discord.differences() == ["content over 2000: Discord accepts it"]
    assert len(discord.deleted) == len(ACCEPTED_MESSAGES) + 1
    assert discord.in_channel == {}


async def test_recorded_message_is_sent_silently_and_deleted(
    discord: RealDiscord,
) -> None:
    recorded = sent(
        "Pong!",
        row(button()),
        flags=4 | 64 | 128,
        attachments=[{"id": 0, "filename": "ads.csv"}],
    )
    assert await discord.differences(recorded) == []
    [post] = posts_of(discord=discord, content="Pong!")
    del post["nonce"]
    assert post == {
        "content": "Pong!",
        "components": [row(button())],
        "flags": 4 | SILENT,
        "allowed_mentions": {"parse": []},
        "enforce_nonce": True,
    }
    assert discord.in_channel == {}


async def test_every_message_is_silent_and_mentions_nobody(
    discord: RealDiscord,
) -> None:
    await discord.differences(sent("Pong!"))
    assert all(post["flags"] == SILENT for post in discord.posts)
    assert all(post["allowed_mentions"] == {"parse": []} for post in discord.posts)


async def test_what_an_edit_leaves_out_comes_from_its_answer(
    discord: RealDiscord,
) -> None:
    rows = [row(button())]
    only_components = SentMessage(
        payload={"components": rows},
        answer=answer_of(content="Kept text", components=rows, flags=64),
    )
    only_content = SentMessage(
        payload={"content": "New text"},
        answer=answer_of(content="New text", components=rows),
    )
    cleared = SentMessage(
        payload={"content": "Removed", "components": None},
        answer=answer_of(content="Removed"),
    )
    assert await discord.differences(only_components, only_content, cleared) == []
    [components_post] = posts_of(discord=discord, content="Kept text")
    assert components_post["components"] == rows
    [content_post] = posts_of(discord=discord, content="New text")
    [sent_row] = content_post["components"]
    assert "id" not in sent_row
    assert "id" not in sent_row["components"][0]
    [cleared_post] = posts_of(discord=discord, content="Removed")
    assert cleared_post["components"] == []


async def test_same_message_is_sent_once(discord: RealDiscord) -> None:
    await discord.differences(
        sent("Pick", row(button(custom_id="a"))),
        sent("Pick", row(button(custom_id="b"))),
        sent("Pick", row(button(custom_id="b", label="Stop"))),
    )
    assert len(posts_of(discord=discord, content="Pick")) == 2


async def test_different_answer_names_the_message_and_the_path(
    discord: RealDiscord,
) -> None:
    def leave_out_style(request: httpx.Request) -> httpx.Response | None:
        if b"Pick" not in request.content:
            return None
        message = discord.keep(json.loads(request.content))
        del message["components"][0]["components"][0]["style"]
        return httpx.Response(200, json=message)

    discord.interfere = leave_out_style
    assert await discord.differences(sent("Pick\none", row(button()))) == [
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


async def test_refused_recorded_message_is_a_difference(discord: RealDiscord) -> None:
    def refuse(request: httpx.Request) -> httpx.Response | None:
        if b"Pong!" not in request.content:
            return None
        return httpx.Response(400, json={"code": 7, "message": "No"})

    discord.interfere = refuse
    [difference] = await discord.differences(sent("Pong!"))
    assert difference.startswith("recorded message 1 'Pong!': Discord refuses it: 400")


async def test_message_is_deleted_when_comparing_raises(
    discord: RealDiscord, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(**_arguments: Any) -> list[str]:
        raise RuntimeError("comparing failed")

    monkeypatch.setattr(discord_contract, "message_differences", fail)
    with pytest.raises(RuntimeError, match="comparing failed"):
        await discord.differences(sent("Pong!"))
    assert len(discord.deleted) == 1
    assert discord.in_channel == {}


async def test_failed_delete_prints_the_message_id(
    discord: RealDiscord, capsys: pytest.CaptureFixture[str]
) -> None:
    def refuse_delete(request: httpx.Request) -> httpx.Response | None:
        if request.method != "DELETE":
            return None
        return httpx.Response(403, json={"code": 50013, "message": "Missing"})

    discord.interfere = refuse_delete
    with pytest.raises(ContractError, match="403"):
        await discord.differences(sent("Pong!"))
    # Nothing more is posted once a message could not be deleted.
    [message_id] = discord.in_channel
    assert f"Message {message_id} may still be in the channel" in (
        capsys.readouterr().out
    )


async def test_waits_as_long_as_a_429_says(discord: RealDiscord) -> None:
    told_to_wait = {"POST": 1.5, "DELETE": 0.25}

    def limit_the_first(request: httpx.Request) -> httpx.Response | None:
        if (seconds := told_to_wait.pop(request.method, None)) is None:
            return None
        return httpx.Response(429, json={"retry_after": seconds, "global": False})

    discord.interfere = limit_the_first
    assert await discord.differences(sent("Pong!")) == []
    assert discord.waits == [1.5, 0.25]
    assert discord.in_channel == {}


async def test_deletes_only_ids_it_was_given(discord: RealDiscord) -> None:
    recorded = sent("Pong!")
    # Someone else's, with the id the fake gave the recorded message.
    foreign_id = recorded.answer["id"]
    foreign = {"id": foreign_id, "content": "Pong!", "nonce": "other"}
    discord.in_channel[foreign_id] = foreign
    deletes_of_given_ids: list[bool] = []

    def watch_deletes(request: httpx.Request) -> None:
        if request.method == "DELETE":
            message_id = request.url.path.removeprefix(f"{MESSAGES_PATH}/")
            deletes_of_given_ids.append(message_id in discord.given_ids)

    discord.interfere = watch_deletes
    await discord.differences(recorded, sent("Pick", row(button())))
    assert deletes_of_given_ids == [True] * (len(ACCEPTED_MESSAGES) + 2)
    assert discord.in_channel == {foreign_id: foreign}


async def test_lost_answer_to_a_post_still_deletes_the_message(
    discord: RealDiscord,
) -> None:
    """The same nonce again: Discord answers with the message it already has."""
    lost: list[httpx.Response] = []

    def lose_the_answer(request: httpx.Request) -> httpx.Response | None:
        if b"Pong!" in request.content and not lost:
            lost.append(discord.answer(request))
            raise httpx.ReadTimeout("too slow")
        return None

    discord.interfere = lose_the_answer
    assert await discord.differences(sent("Pong!")) == []
    assert lost[0].json()["id"] in discord.deleted
    assert discord.in_channel == {}


async def test_answer_that_stays_lost_says_a_message_may_be_left(
    discord: RealDiscord, capsys: pytest.CaptureFixture[str]
) -> None:
    def lose_every_answer(request: httpx.Request) -> httpx.Response | None:
        if request.method == "GET":
            return None
        raise httpx.ReadError("gone")

    discord.interfere = lose_every_answer
    with pytest.raises(ContractError, match="ReadError"):
        await discord.differences()
    assert [request.method for request in discord.requests] == [
        "GET",
        *["POST"] * MAX_ATTEMPTS,
    ]
    assert "A message without a known id may be left" in capsys.readouterr().out


async def test_network_error_at_the_delete_is_tried_again(discord: RealDiscord) -> None:
    lost: list[str] = []

    def lose_the_answer(request: httpx.Request) -> httpx.Response | None:
        if request.method == "DELETE" and not lost:
            discord.answer(request)
            lost.append(request.url.path)
            raise httpx.ReadError("gone")
        return None

    discord.interfere = lose_the_answer
    # The second try is answered 404: the first one did delete it.
    assert await discord.differences(sent("Pong!")) == []
    assert discord.in_channel == {}


async def test_network_error_that_stays_prints_the_message_id(
    discord: RealDiscord, capsys: pytest.CaptureFixture[str]
) -> None:
    def lose_deletes(request: httpx.Request) -> httpx.Response | None:
        if request.method == "DELETE":
            raise httpx.ConnectError("gone")
        return None

    discord.interfere = lose_deletes
    with pytest.raises(ContractError, match="ConnectError"):
        await discord.differences()
    [message_id] = discord.in_channel
    assert f"Message {message_id} may still be in the channel" in (
        capsys.readouterr().out
    )


@pytest.mark.parametrize("status", [401, 403, 404])
async def test_stops_when_the_bot_may_not_post(
    discord: RealDiscord, status: int
) -> None:
    def refuse_posts(request: httpx.Request) -> httpx.Response | None:
        if request.method == "GET":
            return None
        return httpx.Response(status, json={"message": "Missing Access"})

    discord.interfere = refuse_posts
    with pytest.raises(ContractError, match=f"{status}.*Missing Access"):
        await discord.differences()
    assert [request.method for request in discord.requests] == ["GET", "POST"]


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
    discord: RealDiscord,
    settings: ContractSettings,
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
            signal.raise_signal(stop_signal)
            # Lets each one arrive on its own while the request is under way.
            for _ in range(10):
                await asyncio.sleep(0)
        return discord.answer(request)

    def stop(request: httpx.Request) -> Answer:
        is_accepted = b"Pong!" in request.content or method == "DELETE"
        if stopped_at or request.method != method or not is_accepted:
            return None
        stopped_at.append(method)
        return answer_late(request)

    discord.interfere = stop
    if output_is_broken:
        monkeypatch.setattr("sys.stdout", BrokenOutput())
    exit_code = run_contract(
        settings=settings, artifacts_directory=artifacts, transport=discord.transport
    )
    assert exit_code == 130
    assert stopped_at == [method]
    assert discord.in_channel == {}
    assert discord.deleted
    assert discord.requests[-1].method == "DELETE"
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
    discord: RealDiscord,
    settings: ContractSettings,
    artifacts: Path,
    capsys: pytest.CaptureFixture[str],
    stopped_in_the_post: bool,
) -> None:
    async def limit_and_stop() -> httpx.Response:
        if stopped_in_the_post:
            signal.raise_signal(signal.SIGTERM)
            # Lets it arrive before the answer does.
            for _ in range(10):
                await asyncio.sleep(0)
        else:
            asyncio.get_running_loop().call_later(
                0.01, signal.raise_signal, signal.SIGTERM
            )
        return httpx.Response(429, json={"retry_after": 0.5})

    discord.interfere = lambda request: (
        limit_and_stop() if request.method == "POST" else None
    )
    exit_code = run_contract(
        settings=settings, artifacts_directory=artifacts, transport=discord.transport
    )
    assert exit_code == 130
    assert [request.method for request in discord.requests] == ["GET", "POST"]
    assert "may be left" not in capsys.readouterr().out


def test_broken_output_does_not_stop_the_check(
    *,
    discord: RealDiscord,
    settings: ContractSettings,
    artifacts: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("sys.stdout", BrokenOutput())
    exit_code = run_contract(
        settings=settings, artifacts_directory=artifacts, transport=discord.transport
    )
    assert exit_code == 0
    assert discord.in_channel == {}


def test_command_agrees(
    *,
    discord: RealDiscord,
    settings: ContractSettings,
    artifacts: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    exit_code = run_contract(
        settings=settings, artifacts_directory=artifacts, transport=discord.transport
    )
    assert exit_code == 0
    assert len(posts_of(discord=discord, content="Pong!")) == 1
    assert "No difference" in capsys.readouterr().out


def test_command_prints_differences(
    *,
    discord: RealDiscord,
    settings: ContractSettings,
    artifacts: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def refuse(request: httpx.Request) -> httpx.Response | None:
        if request.method == "GET":
            return None
        return httpx.Response(400, json={"code": 7, "message": "No"})

    discord.interfere = refuse
    exit_code = run_contract(
        settings=settings, artifacts_directory=artifacts, transport=discord.transport
    )
    assert exit_code == 1
    output = capsys.readouterr().out
    assert all(f"{rule}: " in output for rule in REFUSED_MESSAGES)
    assert "recorded message 1 'Pong!': " in output


def test_token_goes_to_discord_only_and_is_never_printed(
    *,
    discord: RealDiscord,
    settings: ContractSettings,
    artifacts: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    def refuse_header(request: httpx.Request) -> httpx.Response | None:
        if request.method == "GET":
            return None
        # As h11 words it when a token holds a line break.
        raise httpx.LocalProtocolError(f"Illegal header value b'Bot {TOKEN}'")

    monkeypatch.setattr(discord_contract, "RETRY_SECONDS", 0.0)
    discord.interfere = refuse_header
    exit_code = run_contract(
        settings=settings, artifacts_directory=artifacts, transport=discord.transport
    )
    assert exit_code == 1
    captured = capsys.readouterr()
    assert "LocalProtocolError" in captured.out
    assert TOKEN not in captured.out + captured.err
    for request in discord.requests:
        assert request.url.host == "discord.com"
        assert request.url.scheme == "https"
        assert request.headers["Authorization"] == f"Bot {TOKEN}"
        assert TOKEN not in str(request.url) + request.content.decode()


def test_channel_id_left_out(
    settings: ContractSettings, capsys: pytest.CaptureFixture[str]
) -> None:
    without_channel = settings.model_copy(update={"DISCORD_CONTRACT_CHANNEL_ID": None})
    for check in (run_contract, check_settings):
        assert check(settings=without_channel) == 2
        assert capsys.readouterr().out == (
            "Set DISCORD_CONTRACT_CHANNEL_ID in .env"
            " to a channel the bot may post in.\n"
        )


def test_channel_id_given(settings: ContractSettings) -> None:
    assert check_settings(settings=settings) == 0


def test_nothing_recorded(
    *,
    discord: RealDiscord,
    settings: ContractSettings,
    tmp_path: Path,
    capsys: pytest.CaptureFixture[str],
) -> None:
    exit_code = run_contract(
        settings=settings, artifacts_directory=tmp_path, transport=discord.transport
    )
    assert exit_code == 1
    assert "make scenarios" in capsys.readouterr().out
    assert discord.requests == []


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
    discord: RealDiscord,
    settings: ContractSettings,
    artifacts: Path,
    capsys: pytest.CaptureFixture[str],
    answer: tuple[int, dict[str, Any]],
) -> None:
    status, body = answer
    discord.interfere = lambda _request: httpx.Response(status, json=body)
    exit_code = run_contract(
        settings=settings, artifacts_directory=artifacts, transport=discord.transport
    )
    assert exit_code == 1
    assert [request.method for request in discord.requests] == ["GET"]
    said = "spam-1" if status == 200 else body["message"]
    assert said in capsys.readouterr().out


async def test_long_wait_after_a_lost_answer_stops(
    discord: RealDiscord, capsys: pytest.CaptureFixture[str]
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

    discord.interfere = lose_then_limit
    with pytest.raises(ContractError, match="429"):
        await discord.differences()
    assert len(posts) == 3
    assert discord.waits == [1.0, 40.0]
    assert "A message without a known id may be left" in capsys.readouterr().out


async def test_time_in_requests_counts_after_a_lost_answer(
    discord: RealDiscord,
) -> None:
    posts: list[httpx.Request] = []

    def lose_slowly(request: httpx.Request) -> httpx.Response | None:
        if request.method != "POST":
            return None
        posts.append(request)
        discord.seconds_in_requests += 35.0
        raise httpx.ReadTimeout("too slow")

    discord.interfere = lose_slowly
    with pytest.raises(ContractError, match="ReadTimeout"):
        await discord.differences()
    # 36 seconds after the first answer was lost, then 72.
    assert len(posts) == 3


async def test_long_wait_at_a_delete_prints_the_message_id(
    discord: RealDiscord, capsys: pytest.CaptureFixture[str]
) -> None:
    def limit_deletes(request: httpx.Request) -> httpx.Response | None:
        if request.method != "DELETE":
            return None
        return httpx.Response(429, json={"retry_after": 3600.0})

    discord.interfere = limit_deletes
    with pytest.raises(ContractError, match="429"):
        await discord.differences()
    [message_id] = discord.in_channel
    assert f"Message {message_id} may still be in the channel" in (
        capsys.readouterr().out
    )
    assert discord.waits == []


async def test_long_wait_without_a_lost_answer_is_waited_out(
    discord: RealDiscord,
) -> None:
    told_to_wait = [300.0]

    def limit_the_first(request: httpx.Request) -> httpx.Response | None:
        if request.method != "POST" or not told_to_wait:
            return None
        return httpx.Response(429, json={"retry_after": told_to_wait.pop()})

    discord.interfere = limit_the_first
    assert await discord.differences() == []
    assert discord.waits == [300.0]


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
    *, discord: RealDiscord, headers: dict[str, str], seconds: float
) -> None:
    limited: list[httpx.Request] = []

    def limit_the_first(request: httpx.Request) -> httpx.Response | None:
        if limited:
            return None
        limited.append(request)
        return httpx.Response(429, text="<html>Slow down</html>", headers=headers)

    discord.interfere = limit_the_first
    assert await discord.differences() == []
    assert discord.waits == [seconds]


async def test_refusal_without_json_is_a_difference(discord: RealDiscord) -> None:
    def refuse_long_content(request: httpx.Request) -> httpx.Response | None:
        if b"x" * 2001 not in request.content:
            return None
        return httpx.Response(400, text="<html>Bad request</html>")

    discord.interfere = refuse_long_content
    [difference] = await discord.differences()
    assert difference.startswith("content over 2000: ")
    assert "<html>Bad request</html>" in difference


async def test_differences_found_before_it_stops_are_printed(
    discord: RealDiscord, capsys: pytest.CaptureFixture[str]
) -> None:
    posts: list[httpx.Request] = []

    def differ_then_forbid(request: httpx.Request) -> httpx.Response | None:
        if request.method != "POST":
            return None
        posts.append(request)
        status = 400 if len(posts) == 1 else 403
        return httpx.Response(status, json={"message": "Other"})

    discord.interfere = differ_then_forbid
    with pytest.raises(ContractError, match="403"):
        await discord.differences()
    assert "content over 2000: " in capsys.readouterr().out
