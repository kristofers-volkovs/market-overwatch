"""A local Discord: the REST routes and the gateway the bot uses, held to the rules.

A request Discord refuses is answered as Discord answers it. Whatever the fake does
not know is a problem too, never a guess; an unexpected problem fails the scenario.
"""

import asyncio
import json
import logging
from collections.abc import Sequence
from contextlib import AbstractContextManager, suppress
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import Any

import discord
from aiohttp import web
from aiohttp.typedefs import Handler

from scenarios.harness.discord.body import read_payload
from scenarios.harness.discord.gateway import FakeGateway, interaction_event
from scenarios.harness.discord.look_alike import ATTACHMENTS_PATH, LookAlikePage
from scenarios.harness.discord.problems import ProblemList
from scenarios.harness.discord.rules import (
    DEFER_MESSAGE,
    EPHEMERAL,
    MODAL_INTERACTION,
    OPEN_MODAL,
    REPLY_DEADLINE_SECONDS,
    SEND_MESSAGE,
    UPDATE_MESSAGE,
    DiscordRefusal,
    check_callback_type,
    check_commands,
    check_modal,
)
from scenarios.harness.discord.state import (
    BOT_USER,
    OWNER_USER,
    Interaction,
    Message,
    MessageOrigin,
    MessageStore,
    RecordedMessage,
    SnowflakeSource,
    message_object,
)
from scenarios.harness.errors import ScenarioHarnessError
from scenarios.harness.ids import APPLICATION_ID, CHANNEL_ID, GUILD_ID

logger = logging.getLogger(__name__)

API_PREFIX = "/api/v10"
GATEWAY_PATH = "/gateway/"
JSON_CONTENT_TYPE = "application/json"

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


async def send_now(*, request: web.Request, response: web.Response) -> None:
    """Send the answer before the page changes, not after the handler returns.

    The owner must not act before the bot can know of its message.
    """
    with suppress(ConnectionError):  # the bot left
        await response.prepare(request)
        await response.write_eof()


class FakeDiscordServer:
    """aiohttp application on 127.0.0.1 with one server, one channel and one bot."""

    def __init__(
        self, *, reply_deadline_seconds: float = REPLY_DEADLINE_SECONDS
    ) -> None:
        self.__reply_deadline_seconds = reply_deadline_seconds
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
        self.__messages = MessageStore(snowflakes=self.__snowflakes)
        self.__recorded_messages: list[RecordedMessage] = []
        self.__interactions: dict[str, Interaction] = {}  # by token

    async def start(self) -> None:
        application = web.Application(middlewares=[self.__answer_errors])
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
            f"{API_PREFIX}/channels/{{channel_id}}/messages",
            self.__create_channel_message,
        )
        webhook = f"{API_PREFIX}/webhooks/{APPLICATION_ID}/{{token}}"
        router.add_post(webhook, self.__follow_up)
        original = f"{webhook}/messages/@original"
        router.add_patch(original, self.__edit_original)
        router.add_delete(original, self.__delete_original)
        self.__page.add_routes(router)
        router.add_route("*", "/{path:.*}", self.__unknown_route)

        self.__runner = web.AppRunner(application)
        await self.__runner.setup()
        # Port 0: the operating system picks a free one.
        await web.TCPSite(self.__runner, "127.0.0.1", 0).start()
        host, port = self.__runner.addresses[0][:2]
        self.__address = f"{host}:{port}"

    async def stop(self) -> None:
        for interaction in self.__interactions.values():
            interaction.stop_deadline()
            interaction.settled.set()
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
    def look_alike_page(self) -> LookAlikePage:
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
        return self.__messages.all

    @property
    def channel_messages(self) -> list[Message]:
        return [message for message in self.messages if not message.from_interaction]

    @property
    def recorded_messages(self) -> Sequence[RecordedMessage]:
        return list(self.__recorded_messages)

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
        await interaction.settled.wait()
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
        message = None if message_id is None else self.__messages.find(message_id)
        interaction_id = self.__snowflakes.next()
        interaction = Interaction(
            id=interaction_id,
            token=f"scenario-interaction-{interaction_id}",
            type=interaction_type,
            message=message,
            command_label=command_label,
        )
        self.__interactions[interaction.token] = interaction
        event = interaction_event(
            interaction=interaction,
            data=data,
            message=None if message is None else self.__message_object(message),
        )
        interaction.deadline = asyncio.get_running_loop().call_later(
            self.__reply_deadline_seconds, self.__expire, interaction
        )
        try:
            await self.__gateway.dispatch(event="INTERACTION_CREATE", data=event)
        except Exception:
            # It never reached the bot.
            interaction.stop_deadline()
            raise
        return interaction

    def __started_address(self) -> str:
        if self.__address is None:
            raise ScenarioHarnessError("fake Discord server is not started")
        return self.__address

    def __expire(self, interaction: Interaction) -> None:
        interaction.expired = True
        self.__page.show_failure(interaction)
        # A refused reply is already listed, and is why no reply came in time.
        if not interaction.reply_attempted:
            name = interaction.command_label or f"of type {interaction.type}"
            self.report_problem(
                f"interaction {name} was not answered"
                f" within {self.__reply_deadline_seconds} seconds"
            )
        interaction.settled.set()

    @web.middleware
    async def __answer_errors(
        self, request: web.Request, handler: Handler
    ) -> web.StreamResponse:
        """Answer a request; a refusal and anything the fake cannot do are problems."""
        name = f"{request.method} {request.path}"
        try:
            return await handler(request)
        except DiscordRefusal as refusal:
            self.report_problem(f"{name}: {refusal}")
            return json_answer(refusal.body, status=refusal.status)
        except ScenarioHarnessError as error:
            self.report_problem(f"{name}: {error}")
            return harness_answer(problem=str(error), status=400)
        except Exception as error:
            logger.exception("the fake Discord failed on %s", name)
            self.report_problem(f"{name}: {type(error).__name__}: {error}")
            return harness_answer(problem=type(error).__name__, status=400)

    async def __unknown_route(self, request: web.Request) -> web.Response:
        self.report_problem(f"unknown Discord route: {request.method} {request.path}")
        return harness_answer(problem="unknown route", status=404)

    async def __current_user(self, _request: web.Request) -> web.Response:
        return json_answer(BOT_USER)

    async def __application_info(self, _request: web.Request) -> web.Response:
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
        commands, _ = await read_payload(request)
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
        response = json_answer(self.__commands)
        await send_now(request=request, response=response)
        self.__page.show_commands(self.__commands)
        return response

    async def __create_channel_message(self, request: web.Request) -> web.Response:
        payload, files = await read_payload(request)
        if request.match_info["channel_id"] != str(CHANNEL_ID):
            raise DiscordRefusal(
                status=404, code=UNKNOWN_CHANNEL, message="Unknown Channel"
            )
        message = self.__messages.create(
            payload=payload, files=files, origin=MessageOrigin.CHANNEL_MESSAGE
        )
        return await self.__answer_with_message(
            request=request, payload=payload, message=message
        )

    async def __reply_to_interaction(self, request: web.Request) -> web.Response:
        body, files = await read_payload(request)
        interaction = self.__interactions.get(request.match_info["token"])
        unknown = DiscordRefusal(
            status=404, code=UNKNOWN_INTERACTION, message="Unknown interaction"
        )
        interaction_id = request.match_info["interaction_id"]
        if interaction is None or str(interaction.id) != interaction_id:
            raise unknown
        is_first_attempt = not interaction.reply_attempted
        interaction.reply_attempted = True
        if interaction.expired:
            if is_first_attempt:
                # Already listed, as the missed deadline.
                return json_answer(unknown.body, status=unknown.status)
            raise unknown
        if interaction.callback_type is not None:
            raise DiscordRefusal(
                status=400,
                code=ALREADY_ACKNOWLEDGED,
                message="Interaction has already been acknowledged.",
            )
        # Documented: interactions/receiving-and-responding (Create Interaction Response)
        if request.query.get("with_response") not in ("1", "true"):
            raise ScenarioHarnessError("a reply without with_response is not supported")
        callback_type: int = body["type"]
        data: dict[str, Any] = body.get("data") or {}
        try:
            interaction.original_response = self.__carry_out_callback(
                interaction=interaction,
                callback_type=callback_type,
                data=data,
                files=files,
            )
        except DiscordRefusal as refusal:
            # Assumed: field errors are under `data`, as the callback's body nests it.
            raise refusal.under("data") from None
        interaction.callback_type = callback_type
        interaction.stop_deadline()
        response = json_answer(
            self.__callback_answer(interaction=interaction, data=data)
        )
        if interaction.original_response is None:
            await send_now(request=request, response=response)
            self.__page.open_modal(interaction=interaction, data=data)
        else:
            await self.__send_and_show(
                request=request,
                response=response,
                message=interaction.original_response,
                closes_modal=interaction.type == MODAL_INTERACTION,
            )
        interaction.settled.set()
        return response

    def __carry_out_callback(
        self,
        *,
        interaction: Interaction,
        callback_type: int,
        data: dict[str, Any],
        files: dict[str, bytes],
    ) -> Message | None:
        """The original response this makes; None for a modal, which has none."""
        check_callback_type(
            interaction_type=interaction.type, callback_type=callback_type
        )
        if callback_type == SEND_MESSAGE:
            return self.__messages.create(
                payload=data,
                files=files,
                origin=MessageOrigin.REPLY,
                command_label=interaction.command_label,
            )
        if callback_type == DEFER_MESSAGE:
            return self.__messages.defer(
                flags=data.get("flags") or 0, command_label=interaction.command_label
            )
        if callback_type == OPEN_MODAL:
            check_modal(data=data)
            return None
        if interaction.message is None:
            raise ScenarioHarnessError("the interaction is on no message to edit")
        if callback_type == UPDATE_MESSAGE:
            self.__messages.edit(message=interaction.message, payload=data, files=files)
        return interaction.message

    def __callback_answer(
        self, *, interaction: Interaction, data: dict[str, Any]
    ) -> dict[str, Any]:
        """What the bot gets back for its reply; records the message it holds.

        Documented: interactions/receiving-and-responding (Interaction Callback
        Response Object).
        """
        callback: dict[str, Any] = {
            "id": str(interaction.id),
            "type": interaction.type,
        }
        resource: dict[str, Any] = {"type": interaction.callback_type}
        message = interaction.original_response
        if message is not None:
            if interaction.callback_type in CALLBACKS_MAKING_A_MESSAGE:
                callback |= {
                    "response_message_id": str(message.id),
                    "response_message_loading": message.loading,
                    "response_message_ephemeral": message.ephemeral,
                }
            if interaction.callback_type in CALLBACKS_WITH_MESSAGE:
                resource["message"] = self.__record_message(
                    payload=data, message=message
                )
        return {"interaction": callback, "resource": resource}

    async def __follow_up(self, request: web.Request) -> web.Response:
        payload, files = await read_payload(request)
        message = self.__original_response(request)
        if message.loading:
            # Documented: interactions/receiving-and-responding (Create Followup
            # Message), it fills the deferred reply, whose ephemeral flag stays.
            self.__messages.edit(
                message=message,
                payload=payload | {"flags": (payload.get("flags") or 0) & ~EPHEMERAL},
                files=files,
            )
        else:
            message = self.__messages.create(
                payload=payload, files=files, origin=MessageOrigin.FOLLOW_UP
            )
        return await self.__answer_with_message(
            request=request, payload=payload, message=message
        )

    async def __edit_original(self, request: web.Request) -> web.Response:
        payload, files = await read_payload(request)
        message = self.__original_response(request)
        self.__messages.edit(message=message, payload=payload, files=files)
        return await self.__answer_with_message(
            request=request, payload=payload, message=message
        )

    async def __delete_original(self, request: web.Request) -> web.Response:
        """Documented: interactions/receiving-and-responding (Delete Original
        Interaction Response); after a deferred update that is the message acted on."""
        message = self.__original_response(request)
        self.__messages.delete(message)
        response = web.Response(status=204)
        await send_now(request=request, response=response)
        self.__page.remove_message(message.id)
        return response

    def __original_response(self, request: web.Request) -> Message:
        """The `@original` message of the interaction whose token the route names."""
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
        if interaction.original_response is None:
            raise ScenarioHarnessError(
                "what Discord does with the webhook of a modal's interaction is unknown"
            )
        return interaction.original_response

    def __message_object(self, message: Message) -> dict[str, Any]:
        return message_object(
            message=message,
            attachments_url=f"http://{self.__started_address()}{ATTACHMENTS_PATH}",
        )

    def __record_message(
        self, *, payload: dict[str, Any], message: Message
    ) -> dict[str, Any]:
        """Record an accepted message request with what it is answered."""
        answer = self.__message_object(message)
        self.__recorded_messages.append(RecordedMessage(payload=payload, answer=answer))
        return answer

    async def __answer_with_message(
        self, *, request: web.Request, payload: dict[str, Any], message: Message
    ) -> web.Response:
        response = json_answer(self.__record_message(payload=payload, message=message))
        await self.__send_and_show(request=request, response=response, message=message)
        return response

    async def __send_and_show(
        self,
        *,
        request: web.Request,
        response: web.Response,
        message: Message,
        closes_modal: bool = False,
    ) -> None:
        """Send the bot its answer, then show the message on the page."""
        # A copy: a later edit is not shown before it is answered either.
        answered_message = replace(message)
        await send_now(request=request, response=response)
        self.__page.show_message(message=answered_message, closes_modal=closes_modal)
