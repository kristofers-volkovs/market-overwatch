"""The gateway: the websocket Discord sends the bot its events over.

Documented: events/gateway, events/gateway-events. Text frames of plain JSON;
discord.py takes them although it asks for compression.
"""

import asyncio
import json
import logging
from collections.abc import Callable
from typing import Any

import discord
from aiohttp import WSMessage, WSMsgType, web

from scenarios.harness.discord.state import BOT_USER, OWNER_USER, Interaction
from scenarios.harness.errors import ScenarioHarnessError
from scenarios.harness.ids import APPLICATION_ID, CHANNEL_ID, GUILD_ID, USER_ID

logger = logging.getLogger(__name__)

# Documented: topics/opcodes-and-status-codes
DISPATCH = 0
HEARTBEAT = 1
IDENTIFY = 2
HELLO = 10
HEARTBEAT_ACK = 11
# Close codes.
UNKNOWN_ERROR = 4000
DECODE_ERROR = 4002

HEARTBEAT_INTERVAL_MILLISECONDS = 41250
API_VERSION = 10
GUILD_TEXT_CHANNEL = 0
JOINED_AT = "2026-01-01T00:00:00+00:00"
ATTACHMENT_SIZE_LIMIT_BYTES = 10 * 1024 * 1024

# What the bot may do in the scenario channel: enough for /scrape to post its CSV.
BOT_CHANNEL_PERMISSIONS = discord.Permissions(
    view_channel=True, send_messages=True, attach_files=True
)

CHANNEL: dict[str, Any] = {
    "id": str(CHANNEL_ID),
    "type": GUILD_TEXT_CHANNEL,
    "guild_id": str(GUILD_ID),
    "name": "scenario",
    "position": 0,
    "permission_overwrites": [],
    "nsfw": False,
    "topic": None,
    "parent_id": None,
    "last_message_id": None,
    "rate_limit_per_user": 0,
}


def member_object(*, user: dict[str, Any]) -> dict[str, Any]:
    return {
        "user": user,
        "roles": [],
        "joined_at": JOINED_AT,
        "deaf": False,
        "mute": False,
        "flags": 0,
    }


GUILD: dict[str, Any] = {
    "id": str(GUILD_ID),
    "name": "Scenario server",
    "owner_id": str(USER_ID),
    "unavailable": False,
    "joined_at": JOINED_AT,
    "large": False,
    "member_count": 2,
    "members": [member_object(user=BOT_USER)],
    "channels": [CHANNEL],
    "roles": [
        {
            # The @everyone role has its server's id.
            "id": str(GUILD_ID),
            "name": "@everyone",
            "permissions": str(BOT_CHANNEL_PERMISSIONS.value),
            "position": 0,
            "color": 0,
            "colors": {
                "primary_color": 0,
                "secondary_color": None,
                "tertiary_color": None,
            },
            "hoist": False,
            "managed": False,
            "mentionable": False,
            "flags": 0,
        }
    ],
    "threads": [],
    "voice_states": [],
    "presences": [],
    "stage_instances": [],
    "guild_scheduled_events": [],
    "soundboard_sounds": [],
    "emojis": [],
    "stickers": [],
    "features": [],
    "icon": None,
    "splash": None,
    "banner": None,
    "description": None,
    "verification_level": 0,
    "default_message_notifications": 0,
    "explicit_content_filter": 0,
    "mfa_level": 0,
    "nsfw_level": 0,
    "afk_timeout": 300,
    "afk_channel_id": None,
    "system_channel_id": None,
    "system_channel_flags": 0,
    "rules_channel_id": None,
    "public_updates_channel_id": None,
    "premium_tier": 0,
    "preferred_locale": "en-US",
}


def ready_event(*, resume_gateway_url: str) -> dict[str, Any]:
    return {
        "v": API_VERSION,
        "user": BOT_USER,
        "guilds": [{"id": str(GUILD_ID), "unavailable": True}],
        "session_id": "scenario-session",
        "resume_gateway_url": resume_gateway_url,
        "application": {"id": str(APPLICATION_ID), "flags": 0},
    }


def interaction_event(
    *,
    interaction: Interaction,
    data: dict[str, Any],
    message: dict[str, Any] | None,
) -> dict[str, Any]:
    """INTERACTION_CREATE; `message` is the one a component or a modal is on."""
    event: dict[str, Any] = {
        "id": str(interaction.id),
        "application_id": str(APPLICATION_ID),
        "type": interaction.type,
        "token": interaction.token,
        "version": 1,
        "guild_id": str(GUILD_ID),
        "channel_id": str(CHANNEL_ID),
        "channel": CHANNEL,
        "member": member_object(user=OWNER_USER)
        | {"permissions": str(discord.Permissions.all().value)},
        "app_permissions": str(BOT_CHANNEL_PERMISSIONS.value),
        "locale": "en-US",
        "guild_locale": "en-US",
        "entitlements": [],
        "authorizing_integration_owners": {},
        "context": 0,
        "attachment_size_limit": ATTACHMENT_SIZE_LIMIT_BYTES,
        "data": data,
    }
    if message is not None:
        event["message"] = message
    return event


def read_operation(frame: WSMessage) -> int | None:
    """The operation of a frame, or None when it is no JSON object naming one."""
    if frame.type is not WSMsgType.TEXT:
        return None
    try:
        payload = json.loads(frame.data)
    except json.JSONDecodeError:
        return None
    operation = payload.get("op") if isinstance(payload, dict) else None
    return operation if isinstance(operation, int) else None


class FakeGateway:
    """Brings one bot up, answers its heartbeats and sends it events."""

    def __init__(self, *, report_problem: Callable[[str], None]) -> None:
        self.__report_problem = report_problem
        self.__socket: web.WebSocketResponse | None = None
        self.__sequence = 0
        self.connected = asyncio.Event()  # set after GUILD_CREATE is sent

    async def handle(self, request: web.Request) -> web.WebSocketResponse:
        """Serve one connection of the bot until it closes."""
        socket = web.WebSocketResponse()
        await socket.prepare(request)
        self.__socket = socket
        # Nothing may be raised here: the websocket is the answer to the request.
        try:
            await self.__serve(
                socket=socket, resume_gateway_url=f"ws://{request.host}{request.path}"
            )
        except ConnectionError:
            logger.debug("the bot left while the gateway was sending")
        except Exception as error:
            self.__report_problem(f"gateway: {type(error).__name__}: {error}")
            await socket.close(code=UNKNOWN_ERROR)
        return socket

    async def __serve(
        self, *, socket: web.WebSocketResponse, resume_gateway_url: str
    ) -> None:
        await self.__send(
            operation=HELLO,
            data={"heartbeat_interval": HEARTBEAT_INTERVAL_MILLISECONDS},
        )
        async for frame in socket:
            operation = read_operation(frame)
            if operation is None:
                self.__report_problem(f"gateway: malformed frame {frame.data!r}")
                await socket.close(code=DECODE_ERROR)
            elif operation == HEARTBEAT:
                await self.__send(operation=HEARTBEAT_ACK, data=None)
            elif operation == IDENTIFY:
                await self.dispatch(
                    event="READY",
                    data=ready_event(resume_gateway_url=resume_gateway_url),
                )
                await self.dispatch(event="GUILD_CREATE", data=GUILD)
                self.connected.set()
            else:
                self.__report_problem(f"gateway: unknown operation {operation}")

    async def dispatch(self, *, event: str, data: dict[str, Any]) -> None:
        self.__sequence += 1
        await self.__send(
            operation=DISPATCH, data=data, event=event, sequence=self.__sequence
        )

    async def close(self) -> None:
        if self.__socket is not None:
            await self.__socket.close()

    async def __send(
        self,
        *,
        operation: int,
        data: dict[str, Any] | None,
        event: str | None = None,
        sequence: int | None = None,
    ) -> None:
        if self.__socket is None or self.__socket.closed:
            raise ScenarioHarnessError("the bot is not connected to the fake gateway")
        await self.__socket.send_json(
            {"op": operation, "d": data, "s": sequence, "t": event}
        )
