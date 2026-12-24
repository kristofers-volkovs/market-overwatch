"""A local Discord: the REST routes and the gateway the bot uses, held to the rules.

A request Discord refuses is answered as Discord answers it. Whatever the fake does
not know is a problem too, never a guess; an unexpected problem fails the scenario.
"""

import asyncio
import json
import logging
import re
from collections.abc import Generator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any

import discord
from aiohttp import BodyPartReader, web
from aiohttp.typedefs import Handler

from scenarios.harness.discord.gateway import FakeGateway, interaction_event
from scenarios.harness.discord.rules import (
    CHANNEL_MESSAGE_FLAGS,
    DEFERRED_REPLY_FLAGS,
    EDIT_FLAGS,
    EPHEMERAL,
    REPLY_FLAGS,
    SUPPRESS_EMBEDS,
    DiscordRefusal,
    check_commands,
    check_flags,
    check_message,
    check_modal,
)
from scenarios.harness.discord.state import (
    BOT_USER,
    LOADING,
    OWNER_USER,
    Interaction,
    Message,
    SnowflakeSource,
    kept_components,
    message_object,
)
from scenarios.harness.errors import ScenarioHarnessError
from scenarios.harness.ids import APPLICATION_ID, CHANNEL_ID, GUILD_ID

logger = logging.getLogger(__name__)

API_PREFIX = "/api/v10"
GATEWAY_PATH = "/gateway/"
JSON_CONTENT_TYPE = "application/json"
MULTIPART_CONTENT_TYPE = "multipart/form-data"
PAYLOAD_JSON_PART = "payload_json"

# Documented: interactions/receiving-and-responding (Interaction Type, Callback Type)
COMPONENT = 3
MODAL_SUBMIT = 5
SEND_MESSAGE = 4
DEFER_MESSAGE = 5
DEFER_UPDATE = 6
UPDATE_MESSAGE = 7
OPEN_MODAL = 9
CALLBACK_TYPES = (
    SEND_MESSAGE,
    DEFER_MESSAGE,
    DEFER_UPDATE,
    UPDATE_MESSAGE,
    OPEN_MODAL,
)
CALLBACKS_WITH_MESSAGE = (SEND_MESSAGE, UPDATE_MESSAGE)
CALLBACKS_MAKING_A_MESSAGE = (SEND_MESSAGE, DEFER_MESSAGE)
# Documented: interactions/receiving-and-responding
TOKEN_LIFETIME = timedelta(minutes=15)

# Documented: topics/opcodes-and-status-codes
UNKNOWN_CHANNEL = 10003
UNKNOWN_WEBHOOK = 10015
UNKNOWN_INTERACTION = 10062
ALREADY_ACKNOWLEDGED = 40060
INVALID_WEBHOOK_TOKEN = 50027

HANDLED_MESSAGE_FIELDS = {"content", "components", "flags", "attachments"}
# discord.py sends these; they change nothing a scenario can see.
IGNORED_MESSAGE_FIELDS = {"allowed_mentions", "nonce", "enforce_nonce"}


@dataclass(frozen=True, slots=True, kw_only=True)
class RecordedRequest:
    method: str
    path: str
    query: Mapping[str, str]
    body: Any


@dataclass(frozen=True, slots=True, kw_only=True)
class SentMessage:
    """One message request the fake accepted."""

    payload: dict[str, Any]
    answer: dict[str, Any]


@dataclass(slots=True, kw_only=True)
class ExpectedProblem:
    match: str
    seen: bool = False


def json_answer(body: Any, *, status: int = 200) -> web.Response:
    # discord.py only decodes a body whose content-type is exactly "application/json".
    return web.Response(
        body=json.dumps(body).encode(), status=status, content_type=JSON_CONTENT_TYPE
    )


def harness_answer(*, problem: str, status: int) -> web.Response:
    # Never 5xx, which discord.py retries.
    return json_answer(
        {"code": 0, "message": f"scenario fake: {problem}"}, status=status
    )


async def read_payload(request: web.Request) -> tuple[Any, dict[str, bytes]]:
    """The JSON of a body and its files, which discord.py uploads as multipart."""
    if request.content_type != MULTIPART_CONTENT_TYPE:
        return await request.json(), {}
    payload: Any = {}
    files: dict[str, bytes] = {}
    async for part in await request.multipart():
        if not isinstance(part, BodyPartReader):
            raise ScenarioHarnessError("unknown multipart part: a nested multipart")
        if part.name == PAYLOAD_JSON_PART:
            payload = json.loads(await part.text())
        elif part.filename is not None:
            files[part.filename] = bytes(await part.read())
        else:
            raise ScenarioHarnessError(f"unknown multipart part: {part.name}")
    return payload, files


def require_supported_fields(*, payload: Mapping[str, Any]) -> None:
    unsupported = [
        field
        for field, value in payload.items()
        if value and field not in HANDLED_MESSAGE_FIELDS | IGNORED_MESSAGE_FIELDS
    ]
    if unsupported:
        raise ScenarioHarnessError(f"unsupported message fields: {unsupported}")


def require_callback_type(*, interaction: Interaction, callback_type: int) -> None:
    """Documented: interactions/receiving-and-responding, which type answers what."""
    if callback_type not in CALLBACK_TYPES:
        raise ScenarioHarnessError(f"unknown callback type {callback_type}")
    edits = callback_type in (DEFER_UPDATE, UPDATE_MESSAGE)
    if (edits and interaction.type not in (COMPONENT, MODAL_SUBMIT)) or (
        callback_type == OPEN_MODAL and interaction.type == MODAL_SUBMIT
    ):
        raise ScenarioHarnessError(
            f"callback type {callback_type} cannot answer"
            f" an interaction of type {interaction.type}"
        )


def message_acted_on(interaction: Interaction) -> Message:
    if interaction.message is None:
        raise ScenarioHarnessError("the interaction is on no message to edit")
    return interaction.message


class FakeDiscordServer:
    """aiohttp application on 127.0.0.1 with one server, one channel and one bot."""

    def __init__(self, *, acknowledge_seconds: float = 3.0) -> None:
        self.__acknowledge_seconds = acknowledge_seconds
        self.__runner: web.AppRunner | None = None
        self.__address: str | None = None
        self.__gateway = FakeGateway(report_problem=self.__report)
        self.__snowflakes = SnowflakeSource()
        self.__commands: list[dict[str, Any]] = []
        self.__messages: list[Message] = []
        self.__requests: list[RecordedRequest] = []
        self.__sent_messages: list[SentMessage] = []
        self.__problems: list[str] = []
        self.__unexpected_problems: list[str] = []
        self.__expected_problems: list[ExpectedProblem] = []
        # Both by interaction token.
        self.__interactions: dict[str, Interaction] = {}
        self.__command_labels: dict[str, str | None] = {}
        # Tokens of interactions a reply to which was refused.
        self.__refused_replies: set[str] = set()

    async def start(self) -> None:
        application = web.Application(middlewares=[self.__answer])
        router = application.router
        router.add_get(GATEWAY_PATH, self.__gateway.handle)
        router.add_get(f"{API_PREFIX}/users/@me", self.__current_user)
        router.add_get(f"{API_PREFIX}/oauth2/applications/@me", self.__application_info)
        router.add_put(
            f"{API_PREFIX}/applications/{APPLICATION_ID}/guilds/{GUILD_ID}/commands",
            self.__sync_commands,
        )
        router.add_post(
            f"{API_PREFIX}/interactions/{{interaction_id}}/{{token}}/callback",
            self.__reply_to_interaction,
        )
        router.add_post(
            f"{API_PREFIX}/channels/{{channel_id}}/messages", self.__post_message
        )
        webhook = f"{API_PREFIX}/webhooks/{APPLICATION_ID}/{{token}}"
        router.add_post(webhook, self.__follow_up)
        router.add_patch(f"{webhook}/messages/@original", self.__edit_original)
        router.add_route("*", "/{path:.*}", self.__unknown_route)

        self.__runner = web.AppRunner(application)
        await self.__runner.setup()
        # Port 0: the operating system picks a free one.
        await web.TCPSite(self.__runner, "127.0.0.1", 0).start()
        host, port = self.__runner.addresses[0][:2]
        self.__address = f"{host}:{port}"

    async def stop(self) -> None:
        # An open websocket would hold up the cleanup.
        await self.__gateway.close()
        if self.__runner is not None:
            await self.__runner.cleanup()
            self.__runner = None

    @property
    def base_url(self) -> str:
        return f"http://{self.__started_address()}{API_PREFIX}"

    @property
    def gateway_url(self) -> str:
        return f"ws://{self.__started_address()}{GATEWAY_PATH}"

    @property
    def page_url(self) -> str:
        return f"http://{self.__started_address()}/"

    @property
    def connected(self) -> asyncio.Event:
        """Set once the bot has been sent its server and channel."""
        return self.__gateway.connected

    @property
    def commands(self) -> list[dict[str, Any]]:
        """The commands as last synced, with the ids they were given."""
        return list(self.__commands)

    @property
    def messages(self) -> list[Message]:
        return list(self.__messages)

    @property
    def channel_posts(self) -> list[Message]:
        return [message for message in self.__messages if not message.from_interaction]

    @property
    def requests(self) -> Sequence[RecordedRequest]:
        return list(self.__requests)

    @property
    def sent_messages(self) -> Sequence[SentMessage]:
        return list(self.__sent_messages)

    @property
    def problems(self) -> list[str]:
        """Refusals, missed deadlines and unknown routes, expected ones included."""
        return list(self.__problems)

    @property
    def unexpected_problems(self) -> list[str]:
        return list(self.__unexpected_problems)

    @contextmanager
    def expecting_problem(self, *, match: str) -> Generator[None]:
        """Expect problems matching the pattern inside the block, at least one."""
        expected = ExpectedProblem(match=match)
        self.__expected_problems.append(expected)
        try:
            yield
        finally:
            self.__expected_problems.remove(expected)
        if not expected.seen:
            raise ScenarioHarnessError(
                f"no problem matched {match!r}; problems: {self.__problems}"
            )

    async def interact(
        self,
        *,
        interaction_type: int,
        data: dict[str, Any],
        message_id: int | None = None,
        command_label: str | None = None,
    ) -> Interaction:
        """Send the bot an interaction; return once it is answered or has expired."""
        message = None if message_id is None else self.__find_message(message_id)
        interaction_id = self.__snowflakes.next()
        interaction = Interaction(
            id=interaction_id,
            token=f"scenario-interaction-{interaction_id}",
            type=interaction_type,
            message=message,
        )
        self.__interactions[interaction.token] = interaction
        self.__command_labels[interaction.token] = command_label
        await self.__gateway.dispatch(
            event="INTERACTION_CREATE",
            data=interaction_event(
                interaction=interaction,
                data=data,
                message=None if message is None else self.__object(message),
            ),
        )
        try:
            async with asyncio.timeout(self.__acknowledge_seconds):
                await interaction.answered.wait()
        except TimeoutError:
            if interaction.callback_type is None:
                self.__expire(interaction)
            else:
                # Accepted in time, its answer still on the way to the bot.
                await interaction.answered.wait()
        return interaction

    def __started_address(self) -> str:
        if self.__address is None:
            raise ScenarioHarnessError("fake Discord server is not started")
        return self.__address

    def __find_message(self, message_id: int) -> Message:
        for message in self.__messages:
            if message.id == message_id:
                return message
        raise ScenarioHarnessError(f"no message {message_id} in the channel")

    def __expire(self, interaction: Interaction) -> None:
        interaction.expired = True
        # A refused reply is already listed, and is why no reply came in time.
        if interaction.token not in self.__refused_replies:
            self.__report(
                f"interaction {self.__name(interaction)} was not answered"
                f" within {self.__acknowledge_seconds} seconds"
            )

    def __name(self, interaction: Interaction) -> str:
        label = self.__command_labels[interaction.token]
        return f"of type {interaction.type}" if label is None else label

    def __report(self, problem: str) -> None:
        self.__problems.append(problem)
        matching = [
            expected
            for expected in self.__expected_problems
            if re.search(expected.match, problem)
        ]
        for expected in matching:
            expected.seen = True
        if not matching:
            self.__unexpected_problems.append(problem)

    @web.middleware
    async def __answer(
        self, request: web.Request, handler: Handler
    ) -> web.StreamResponse:
        """Answer a request; a refusal and anything the fake cannot do are problems."""
        interaction = self.__interactions.get(request.match_info.get("token", ""))
        name = f"{request.method} {request.path}"
        try:
            response = await handler(request)
        except DiscordRefusal as refusal:
            # A reply that comes too late was listed when the deadline passed.
            if interaction is None or not interaction.expired:
                self.__report(f"{name}: {refusal}")
            response = json_answer(refusal.body, status=refusal.status)
        except ScenarioHarnessError as error:
            self.__report(f"{name}: {error}")
            response = harness_answer(problem=str(error), status=400)
        except Exception as error:
            logger.exception("the fake Discord failed on %s", name)
            self.__report(f"{name}: {type(error).__name__}: {error}")
            response = harness_answer(problem=type(error).__name__, status=400)
        if isinstance(response, web.WebSocketResponse):
            return response
        try:
            await response.prepare(request)
            await response.write_eof()
        finally:
            # Only now: the owner must not act before the bot can know of its message.
            if interaction is not None and interaction.callback_type is not None:
                interaction.answered.set()
        return response

    async def __read(self, request: web.Request) -> tuple[Any, dict[str, bytes]]:
        payload, files = await read_payload(request)
        self.__record(request=request, body=payload)
        return payload, files

    def __record(self, *, request: web.Request, body: Any) -> None:
        self.__requests.append(
            RecordedRequest(
                method=request.method,
                path=request.path,
                query=dict(request.query),
                body=body,
            )
        )

    async def __unknown_route(self, request: web.Request) -> web.Response:
        text = await request.text()
        self.__record(request=request, body=text or None)
        self.__report(f"unknown Discord route: {request.method} {request.path}")
        return harness_answer(problem="unknown route", status=404)

    async def __current_user(self, request: web.Request) -> web.Response:
        self.__record(request=request, body=None)
        return json_answer(BOT_USER)

    async def __application_info(self, request: web.Request) -> web.Response:
        self.__record(request=request, body=None)
        return json_answer(
            {
                "id": str(APPLICATION_ID),
                "name": BOT_USER["username"],
                "description": "",
                "icon": None,
                "bot_public": False,
                "bot_require_code_grant": False,
                "verify_key": "0" * 64,
                "owner": OWNER_USER,
                "flags": 0,
            }
        )

    async def __sync_commands(self, request: web.Request) -> web.Response:
        commands, _ = await self.__read(request)
        check_commands(commands=commands)
        self.__commands = [
            command
            | {
                "id": str(self.__snowflakes.next()),
                "application_id": str(APPLICATION_ID),
                "guild_id": str(GUILD_ID),
                "version": str(self.__snowflakes.next()),
            }
            for command in commands
        ]
        return json_answer(self.__commands)

    async def __post_message(self, request: web.Request) -> web.Response:
        payload, files = await self.__read(request)
        if request.match_info["channel_id"] != str(CHANNEL_ID):
            raise DiscordRefusal(
                status=404, code=UNKNOWN_CHANNEL, message="Unknown Channel"
            )
        message = self.__send(
            payload=payload,
            files=files,
            allowed_flags=CHANNEL_MESSAGE_FLAGS,
            from_interaction=False,
        )
        return self.__message_answer(payload=payload, message=message)

    async def __reply_to_interaction(self, request: web.Request) -> web.Response:
        body, files = await self.__read(request)
        interaction = self.__interactions.get(request.match_info["token"])
        if (
            interaction is None
            or interaction.expired
            or str(interaction.id) != request.match_info["interaction_id"]
        ):
            raise DiscordRefusal(
                status=404, code=UNKNOWN_INTERACTION, message="Unknown interaction"
            )
        if interaction.callback_type is not None:
            raise DiscordRefusal(
                status=400,
                code=ALREADY_ACKNOWLEDGED,
                message="Interaction has already been acknowledged.",
            )
        callback_type: int = body["type"]
        data: dict[str, Any] = body.get("data") or {}
        try:
            self.__carry_out_callback(
                interaction=interaction,
                callback_type=callback_type,
                data=data,
                files=files,
            )
        except DiscordRefusal, ScenarioHarnessError:
            self.__refused_replies.add(interaction.token)
            raise
        interaction.callback_type = callback_type
        answer = self.__callback_answer(interaction=interaction, data=data)
        # Documented: interactions/receiving-and-responding (Create Interaction Response)
        if request.query.get("with_response") not in ("1", "true"):
            return web.Response(status=204)
        return json_answer(answer)

    def __carry_out_callback(
        self,
        *,
        interaction: Interaction,
        callback_type: int,
        data: dict[str, Any],
        files: dict[str, bytes],
    ) -> None:
        require_callback_type(interaction=interaction, callback_type=callback_type)
        command_label = self.__command_labels[interaction.token]
        try:
            if callback_type == SEND_MESSAGE:
                interaction.message = self.__send(
                    payload=data,
                    files=files,
                    allowed_flags=REPLY_FLAGS,
                    from_interaction=True,
                    command_label=command_label,
                )
            elif callback_type == UPDATE_MESSAGE:
                self.__edit(
                    message=message_acted_on(interaction), payload=data, files=files
                )
        except DiscordRefusal as refusal:
            # Assumed: field errors are under `data`, as the callback's body nests it.
            raise refusal.under("data") from None
        if callback_type == DEFER_UPDATE:
            message_acted_on(interaction)
        elif callback_type == DEFER_MESSAGE:
            flags = data.get("flags") or 0
            check_flags(flags=flags, allowed=DEFERRED_REPLY_FLAGS)
            interaction.message = self.__keep(
                content="",
                components=[],
                flags=flags | LOADING,
                files={},
                from_interaction=True,
                command_label=command_label,
            )
        elif callback_type == OPEN_MODAL:
            check_modal(data=data)

    def __callback_answer(
        self, *, interaction: Interaction, data: dict[str, Any]
    ) -> dict[str, Any]:
        """Documented: interactions/receiving-and-responding (Interaction Callback
        Response Object)."""
        callback: dict[str, Any] = {
            "id": str(interaction.id),
            "type": interaction.type,
        }
        resource: dict[str, Any] = {"type": interaction.callback_type}
        message = interaction.message
        if message is not None:
            if interaction.callback_type in CALLBACKS_MAKING_A_MESSAGE:
                callback |= {
                    "response_message_id": str(message.id),
                    "response_message_loading": message.loading,
                    "response_message_ephemeral": message.ephemeral,
                }
            if interaction.callback_type in CALLBACKS_WITH_MESSAGE:
                resource["message"] = self.__record_sent(payload=data, message=message)
        return {"interaction": callback, "resource": resource}

    async def __follow_up(self, request: web.Request) -> web.Response:
        payload, files = await self.__read(request)
        message = self.__original_message(request)
        if message.loading:
            # Documented: interactions/receiving-and-responding (Create Followup
            # Message), it fills the deferred reply, whose ephemeral flag stays.
            self.__edit(
                message=message,
                payload=payload | {"flags": (payload.get("flags") or 0) & ~EPHEMERAL},
                files=files,
            )
            message.flags &= ~LOADING
        else:
            message = self.__send(
                payload=payload,
                files=files,
                allowed_flags=REPLY_FLAGS,
                from_interaction=True,
            )
        return self.__message_answer(payload=payload, message=message)

    async def __edit_original(self, request: web.Request) -> web.Response:
        payload, files = await self.__read(request)
        message = self.__original_message(request)
        self.__edit(message=message, payload=payload, files=files)
        message.flags &= ~LOADING
        return self.__message_answer(payload=payload, message=message)

    def __original_message(self, request: web.Request) -> Message:
        """The original response of the interaction whose token the route names."""
        interaction = self.__interactions.get(request.match_info["token"])
        # Assumed: before the first reply there is no webhook yet.
        if interaction is None or interaction.callback_type is None:
            raise DiscordRefusal(
                status=404, code=UNKNOWN_WEBHOOK, message="Unknown Webhook"
            )
        started_at = discord.utils.snowflake_time(interaction.id)
        # Assumed: which code a token answers with once it is too old.
        if datetime.now(UTC) - started_at >= TOKEN_LIFETIME:
            raise DiscordRefusal(
                status=401,
                code=INVALID_WEBHOOK_TOKEN,
                message="Invalid Webhook Token",
            )
        if interaction.message is None or interaction.callback_type == OPEN_MODAL:
            raise ScenarioHarnessError(
                "what Discord does with the webhook of a modal's interaction is unknown"
            )
        return interaction.message

    def __send(
        self,
        *,
        payload: dict[str, Any],
        files: dict[str, bytes],
        allowed_flags: int,
        from_interaction: bool,
        command_label: str | None = None,
    ) -> Message:
        """Check a new message and keep it."""
        require_supported_fields(payload=payload)
        flags = payload.get("flags") or 0
        check_flags(flags=flags, allowed=allowed_flags)
        check_message(payload=payload, has_files=bool(files))
        return self.__keep(
            content=payload.get("content") or "",
            components=payload.get("components") or [],
            flags=flags,
            files=files,
            from_interaction=from_interaction,
            command_label=command_label,
        )

    def __keep(
        self,
        *,
        content: str,
        components: list[dict[str, Any]],
        flags: int,
        files: dict[str, bytes],
        from_interaction: bool,
        command_label: str | None,
    ) -> Message:
        message = Message(
            id=self.__snowflakes.next(),
            # Assumed: Discord strips the content at both ends.
            content=content.strip(),
            components=kept_components(components),
            flags=flags,
            files=files,
            posted_at=datetime.now(UTC),
            command_label=command_label,
            from_interaction=from_interaction,
        )
        self.__messages.append(message)
        return message

    def __edit(
        self, *, message: Message, payload: dict[str, Any], files: dict[str, bytes]
    ) -> None:
        """Change the message; what the payload leaves out stays as it was."""
        require_supported_fields(payload=payload)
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
        message.content = (left["content"] or "").strip()
        if "components" in payload:
            message.components = kept_components(left["components"] or [])
        message.files = left_files

    def __object(self, message: Message) -> dict[str, Any]:
        return message_object(
            message=message, attachments_url=f"{self.page_url}attachments"
        )

    def __record_sent(
        self, *, payload: dict[str, Any], message: Message
    ) -> dict[str, Any]:
        """Record an accepted message request with what it is answered."""
        answer = self.__object(message)
        self.__sent_messages.append(SentMessage(payload=payload, answer=answer))
        return answer

    def __message_answer(
        self, *, payload: dict[str, Any], message: Message
    ) -> web.Response:
        return json_answer(self.__record_sent(payload=payload, message=message))
