"""A local Discord: the REST routes and the gateway the bot uses, held to the rules.

A request Discord refuses is answered as Discord answers it. Whatever the fake does
not know is a problem too, never a guess; an unexpected problem fails the scenario.
"""

import asyncio
import json
import logging
from collections.abc import Callable, Mapping, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from functools import partial
from typing import Any

import discord
from aiohttp import web
from aiohttp.typedefs import Handler

from scenarios.harness.discord.body import read_payload
from scenarios.harness.discord.gateway import FakeGateway, interaction_event
from scenarios.harness.discord.look_alike import LookAlikePage
from scenarios.harness.discord.problems import ProblemList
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
    kept_content,
    message_object,
)
from scenarios.harness.errors import ScenarioHarnessError
from scenarios.harness.ids import APPLICATION_ID, CHANNEL_ID, GUILD_ID

logger = logging.getLogger(__name__)

API_PREFIX = "/api/v10"
GATEWAY_PATH = "/gateway/"
JSON_CONTENT_TYPE = "application/json"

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

# What the page may show once the bot has the answer to its request.
PAGE_CHANGE: web.RequestKey[Callable[[], None]] = web.RequestKey("page_change")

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
class SentInteraction:
    """An interaction with what only the server needs to know of it."""

    interaction: Interaction
    command_label: str | None
    # Runs until a reply is accepted, whether or not anyone waits in `interact`.
    deadline: asyncio.TimerHandle | None = None
    # Set once the interaction is answered or has expired, or the server stops.
    settled: asyncio.Event = field(default_factory=asyncio.Event)
    reply_refused: bool = False
    # The missed deadline is listed, the reply that missed it has not come yet.
    late_reply_due: bool = False

    def stop_deadline(self) -> None:
        if self.deadline is not None:
            self.deadline.cancel()
            self.deadline = None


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
        self.__problems = ProblemList()
        self.__gateway = FakeGateway(report_problem=self.report_problem)
        self.__page = LookAlikePage(
            send_interaction=self.send_interaction,
            report_problem=self.report_problem,
        )
        self.__snowflakes = SnowflakeSource()
        self.__commands: list[dict[str, Any]] = []
        self.__messages: list[Message] = []
        self.__requests: list[RecordedRequest] = []
        self.__sent_messages: list[SentMessage] = []
        self.__interactions: dict[str, SentInteraction] = {}  # by token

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
        self.__page.add_routes(router)
        router.add_route("*", "/{path:.*}", self.__unknown_route)

        self.__runner = web.AppRunner(application)
        await self.__runner.setup()
        # Port 0: the operating system picks a free one.
        await web.TCPSite(self.__runner, "127.0.0.1", 0).start()
        host, port = self.__runner.addresses[0][:2]
        self.__address = f"{host}:{port}"

    async def stop(self) -> None:
        for sent in self.__interactions.values():
            sent.stop_deadline()
            sent.settled.set()
        # An open websocket would hold up the cleanup.
        await self.__page.close()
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
    def page(self) -> LookAlikePage:
        """What the look-alike page is shown."""
        return self.__page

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
    def last_callback_type(self) -> int | None:
        """How the bot answered the latest interaction, which the page may not show.

        None when it has not answered, or when there was no interaction yet.
        """
        if not self.__interactions:
            return None
        [*_, latest] = self.__interactions.values()
        return latest.interaction.callback_type

    @property
    def requests(self) -> Sequence[RecordedRequest]:
        return list(self.__requests)

    @property
    def sent_messages(self) -> Sequence[SentMessage]:
        return list(self.__sent_messages)

    @property
    def problems(self) -> list[str]:
        """Refusals, missed deadlines and unknown routes, expected ones included."""
        return self.__problems.all

    @property
    def unexpected_problems(self) -> list[str]:
        return self.__problems.unexpected

    def report_problem(self, problem: str) -> None:
        """Add to the problems; one that is not expected now fails the scenario."""
        self.__problems.report(problem)
        self.__page.announce_change()

    def expecting_problem(self, *, match: str) -> AbstractContextManager[None]:
        """Expect problems matching the pattern inside the block, at least one."""
        return self.__problems.expecting(match=match)

    async def interact(
        self,
        *,
        interaction_type: int,
        data: dict[str, Any],
        message_id: int | None = None,
        command_label: str | None = None,
    ) -> Interaction:
        """Send the bot an interaction; return once it is answered or has expired.

        It expires on time also when the caller stops waiting.
        """
        interaction = await self.send_interaction(
            interaction_type=interaction_type,
            data=data,
            message_id=message_id,
            command_label=command_label,
        )
        await self.__interactions[interaction.token].settled.wait()
        if interaction.callback_type is None and not interaction.expired:
            raise ScenarioHarnessError("the fake Discord stopped before any reply")
        return interaction

    async def send_interaction(
        self,
        *,
        interaction_type: int,
        data: dict[str, Any],
        message_id: int | None,
        command_label: str | None,
    ) -> Interaction:
        """Send the bot an interaction, which from now on has to be answered in time."""
        message = None if message_id is None else self.__find_message(message_id)
        interaction_id = self.__snowflakes.next()
        interaction = Interaction(
            id=interaction_id,
            token=f"scenario-interaction-{interaction_id}",
            type=interaction_type,
            message=message,
        )
        sent = SentInteraction(interaction=interaction, command_label=command_label)
        self.__interactions[interaction.token] = sent
        event = interaction_event(
            interaction=interaction,
            data=data,
            message=None if message is None else self.__object(message),
        )
        sent.deadline = asyncio.get_running_loop().call_later(
            self.__acknowledge_seconds, self.__expire, sent
        )
        try:
            await self.__gateway.dispatch(event="INTERACTION_CREATE", data=event)
        except Exception:
            # It never reached the bot.
            sent.stop_deadline()
            raise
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

    def __expire(self, sent: SentInteraction) -> None:
        sent.interaction.expired = True
        self.__page.show_failure(
            interaction=sent.interaction,
            command_label=sent.command_label,
            in_modal=sent.interaction.type == MODAL_SUBMIT,
        )
        # A refused reply is already listed, and is why no reply came in time.
        if not sent.reply_refused:
            name = sent.command_label or f"of type {sent.interaction.type}"
            self.report_problem(
                f"interaction {name} was not answered"
                f" within {self.__acknowledge_seconds} seconds"
            )
            sent.late_reply_due = True
        sent.settled.set()

    @web.middleware
    async def __answer(
        self, request: web.Request, handler: Handler
    ) -> web.StreamResponse:
        """Answer a request; a refusal and anything the fake cannot do are problems."""
        name = f"{request.method} {request.path}"
        try:
            response = await handler(request)
        except DiscordRefusal as refusal:
            self.report_problem(f"{name}: {refusal}")
            response = json_answer(refusal.body, status=refusal.status)
        except ScenarioHarnessError as error:
            self.report_problem(f"{name}: {error}")
            response = harness_answer(problem=str(error), status=400)
        except Exception as error:
            logger.exception("the fake Discord failed on %s", name)
            self.report_problem(f"{name}: {type(error).__name__}: {error}")
            response = harness_answer(problem=type(error).__name__, status=400)
        if isinstance(response, web.WebSocketResponse):
            return response
        try:
            await response.prepare(request)
            await response.write_eof()
        finally:
            # Only now: the owner must not act before the bot can know of its message.
            if (show_change := request.get(PAGE_CHANGE)) is not None:
                show_change()
            sent = self.__interactions.get(request.match_info.get("token", ""))
            if sent is not None and sent.interaction.callback_type is not None:
                sent.interaction.answered.set()
                sent.settled.set()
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
        self.report_problem(f"unknown Discord route: {request.method} {request.path}")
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
        show_commands: Callable[[], None] = partial(
            self.__page.show_commands, self.__commands
        )
        request[PAGE_CHANGE] = show_commands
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
        return self.__message_answer(request=request, payload=payload, message=message)

    async def __reply_to_interaction(self, request: web.Request) -> web.Response:
        body, files = await self.__read(request)
        sent = self.__interactions.get(request.match_info["token"])
        unknown = DiscordRefusal(
            status=404, code=UNKNOWN_INTERACTION, message="Unknown interaction"
        )
        interaction_id = request.match_info["interaction_id"]
        if sent is None or str(sent.interaction.id) != interaction_id:
            raise unknown
        interaction = sent.interaction
        if sent.late_reply_due:
            # Already listed, as the missed deadline.
            sent.late_reply_due = False
            return json_answer(unknown.body, status=unknown.status)
        if interaction.expired:
            raise unknown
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
                sent=sent,
                callback_type=callback_type,
                data=data,
                files=files,
            )
        except DiscordRefusal, ScenarioHarnessError:
            sent.reply_refused = True
            raise
        interaction.callback_type = callback_type
        sent.stop_deadline()
        request[PAGE_CHANGE] = self.__change_by_reply(
            interaction=interaction, data=data
        )
        answer = self.__callback_answer(interaction=interaction, data=data)
        # Documented: interactions/receiving-and-responding (Create Interaction Response)
        if request.query.get("with_response") not in ("1", "true"):
            return web.Response(status=204)
        return json_answer(answer)

    def __carry_out_callback(
        self,
        *,
        sent: SentInteraction,
        callback_type: int,
        data: dict[str, Any],
        files: dict[str, bytes],
    ) -> None:
        interaction = sent.interaction
        require_callback_type(interaction=interaction, callback_type=callback_type)
        try:
            if callback_type == SEND_MESSAGE:
                interaction.message = self.__send(
                    payload=data,
                    files=files,
                    allowed_flags=REPLY_FLAGS,
                    from_interaction=True,
                    command_label=sent.command_label,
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
                command_label=sent.command_label,
            )
        elif callback_type == OPEN_MODAL:
            check_modal(data=data)

    def __change_by_reply(
        self, *, interaction: Interaction, data: dict[str, Any]
    ) -> Callable[[], None]:
        if interaction.callback_type == OPEN_MODAL:
            return partial(self.__page.open_modal, interaction=interaction, data=data)
        return partial(
            self.__page.show_message,
            message=replace(message_acted_on(interaction)),
            closes_modal=interaction.type == MODAL_SUBMIT,
        )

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
                is_follow_up=True,
            )
        return self.__message_answer(request=request, payload=payload, message=message)

    async def __edit_original(self, request: web.Request) -> web.Response:
        payload, files = await self.__read(request)
        message = self.__original_message(request)
        self.__edit(message=message, payload=payload, files=files)
        message.flags &= ~LOADING
        return self.__message_answer(request=request, payload=payload, message=message)

    def __original_message(self, request: web.Request) -> Message:
        """The original response of the interaction whose token the route names."""
        sent = self.__interactions.get(request.match_info["token"])
        # Assumed: before the first reply there is no webhook yet.
        if sent is None or sent.interaction.callback_type is None:
            raise DiscordRefusal(
                status=404, code=UNKNOWN_WEBHOOK, message="Unknown Webhook"
            )
        interaction = sent.interaction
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
        is_follow_up: bool = False,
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
            is_follow_up=is_follow_up,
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
        is_follow_up: bool = False,
    ) -> Message:
        message = Message(
            id=self.__snowflakes.next(),
            content=kept_content(content),
            components=kept_components(components),
            flags=flags,
            files=files,
            posted_at=datetime.now(UTC),
            command_label=command_label,
            from_interaction=from_interaction,
            is_follow_up=is_follow_up,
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
        message.content = kept_content(left["content"] or "")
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
        self, *, request: web.Request, payload: dict[str, Any], message: Message
    ) -> web.Response:
        # A copy: a later edit is not shown before it is answered either.
        show_message: Callable[[], None] = partial(
            self.__page.show_message, message=replace(message)
        )
        request[PAGE_CHANGE] = show_message
        return json_answer(self.__record_sent(payload=payload, message=message))
