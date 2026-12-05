"""Local stand-in for the Discord REST API: answers what the bot needs, records everything."""

import asyncio
import contextlib
import itertools
import json
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from aiohttp import BodyPartReader, web

from scenarios.harness.errors import ScenarioHarnessError
from scenarios.harness.ids import APPLICATION_ID, CHANNEL_ID, USER_ID

API_PREFIX = "/api/v10"
FIRST_GENERATED_SNOWFLAKE = 910000000000000001
JSON_CONTENT_TYPE = "application/json"
MULTIPART_CONTENT_TYPE = "multipart/form-data"
PAYLOAD_JSON_PART = "payload_json"
DEFAULT_MESSAGE_TYPE = 0
MESSAGE_TIMESTAMP = "2026-01-01T00:00:00+00:00"


@dataclass(frozen=True, slots=True, kw_only=True)
class RecordedRequest:
    method: str
    path: str
    query: Mapping[str, str]
    body: Any


@dataclass(frozen=True, slots=True, kw_only=True)
class ChannelMessage:
    """A message the bot posted in a channel, with its attachments' bytes."""

    content: str
    files: dict[str, bytes]


def discord_json(payload: Any, *, status: int = 200) -> web.Response:
    # discord.py only decodes a body whose content-type is exactly "application/json".
    return web.Response(
        body=json.dumps(payload).encode(),
        status=status,
        content_type=JSON_CONTENT_TYPE,
    )


@dataclass(frozen=True, slots=True, kw_only=True)
class MessageRequest:
    """A message the bot sent, read from a JSON or a multipart (file upload) body."""

    payload: dict[str, Any]
    files: dict[str, bytes]
    unexpected_parts: list[str | None]


def message_object(
    *,
    message_id: int,
    channel_id: int,
    content: str,
    components: list[dict[str, Any]],
    attachments: list[dict[str, Any]],
) -> dict[str, Any]:
    """The keys discord.py 2.7.1 reads when it builds a Message."""
    return {
        "id": str(message_id),
        "channel_id": str(channel_id),
        "type": DEFAULT_MESSAGE_TYPE,
        "content": content,
        "author": fake_user(user_id=APPLICATION_ID, username="scenario-bot")
        | {"bot": True},
        "attachments": attachments,
        "embeds": [],
        "mentions": [],
        "mention_roles": [],
        "mention_everyone": False,
        "pinned": False,
        "tts": False,
        "timestamp": MESSAGE_TIMESTAMP,
        "edited_timestamp": None,
        "flags": 0,
        "components": components,
    }


def fake_user(*, user_id: int, username: str) -> dict[str, Any]:
    return {
        "id": str(user_id),
        "username": username,
        "discriminator": "0",
        "avatar": None,
    }


class FakeDiscordServer:
    """aiohttp app on 127.0.0.1; unknown routes are recorded and answered 404."""

    def __init__(self) -> None:
        self.__runner: web.AppRunner | None = None
        self.__port: int | None = None
        self.__requests: list[RecordedRequest] = []
        self.__unknown_requests: list[RecordedRequest] = []
        self.__commands_by_guild: dict[int, list[dict[str, Any]]] = {}
        self.__callbacks: dict[int, RecordedRequest] = {}
        self.__callback_events: defaultdict[int, asyncio.Event] = defaultdict(
            asyncio.Event
        )
        self.__snowflakes = itertools.count(FIRST_GENERATED_SNOWFLAKE)
        self.__channel_messages: defaultdict[int, list[ChannelMessage]] = defaultdict(
            list
        )
        self.__message_posted = asyncio.Condition()
        # Interaction token -> the original response as last edited.
        self.__original_responses: dict[str, dict[str, Any]] = {}
        self.__original_response_edited = asyncio.Condition()

    async def start(self) -> None:
        application = web.Application()
        application.router.add_get(f"{API_PREFIX}/users/@me", self.__current_user)
        application.router.add_get(
            f"{API_PREFIX}/oauth2/applications/@me", self.__application_info
        )
        application.router.add_put(
            f"{API_PREFIX}/applications/{{application_id}}/guilds/{{guild_id}}/commands",
            self.__overwrite_guild_commands,
        )
        application.router.add_post(
            f"{API_PREFIX}/interactions/{{interaction_id}}/{{token}}/callback",
            self.__interaction_callback,
        )
        application.router.add_post(
            f"{API_PREFIX}/channels/{{channel_id}}/messages", self.__create_message
        )
        application.router.add_patch(
            f"{API_PREFIX}/webhooks/{{application_id}}/{{token}}/messages/@original",
            self.__edit_original_response,
        )
        application.router.add_post(
            f"{API_PREFIX}/webhooks/{{application_id}}/{{token}}",
            self.__create_followup,
        )
        application.router.add_route("*", "/{path:.*}", self.__unknown_route)

        self.__runner = web.AppRunner(application)
        await self.__runner.setup()
        # Port 0: the operating system picks a free one.
        await web.TCPSite(self.__runner, "127.0.0.1", 0).start()
        self.__port = self.__runner.addresses[0][1]

    async def stop(self) -> None:
        if self.__runner is not None:
            await self.__runner.cleanup()
            self.__runner = None

    @property
    def base_url(self) -> str:
        if self.__port is None:
            raise ScenarioHarnessError("fake Discord server is not started")
        return f"http://127.0.0.1:{self.__port}{API_PREFIX}"

    @property
    def requests(self) -> Sequence[RecordedRequest]:
        return list(self.__requests)

    @property
    def unknown_requests(self) -> Sequence[RecordedRequest]:
        return list(self.__unknown_requests)

    def synced_commands(self, *, guild_id: int) -> list[dict[str, Any]]:
        """Commands from the latest bulk overwrite for the guild, as the fake answered them."""
        return list(self.__commands_by_guild.get(guild_id, []))

    async def wait_for_callback(self, *, interaction_id: int) -> RecordedRequest:
        """Wait, without a timeout, until the interaction's callback is recorded."""
        await self.__callback_events[interaction_id].wait()
        return self.__callbacks[interaction_id]

    async def wait_for_channel_message(
        self, *, channel_id: int, index: int
    ) -> ChannelMessage:
        """Wait, without a timeout, until the channel has message number `index` (0-based)."""
        messages = self.__channel_messages[channel_id]
        async with self.__message_posted:
            await self.__message_posted.wait_for(lambda: len(messages) > index)
        return messages[index]

    async def wait_for_original_response(self, *, token: str) -> dict[str, Any]:
        """Wait, without a timeout, until the interaction's original response is edited.

        Returns the message as last edited: content and components the bot has not
        sent again are kept, as Discord keeps them.
        """
        async with self.__original_response_edited:
            await self.__original_response_edited.wait_for(
                lambda: token in self.__original_responses
            )
        return self.__original_responses[token]

    async def __record(self, request: web.Request) -> RecordedRequest:
        raw_body = await request.text()
        body: Any = None
        if raw_body:
            body = raw_body
            if request.content_type == JSON_CONTENT_TYPE:
                # A decode error here would answer 500, which discord.py retries.
                with contextlib.suppress(json.JSONDecodeError):
                    body = json.loads(raw_body)
        recorded = RecordedRequest(
            method=request.method,
            path=request.path,
            query=dict(request.query),
            body=body,
        )
        self.__requests.append(recorded)
        return recorded

    async def __current_user(self, request: web.Request) -> web.Response:
        await self.__record(request)
        return discord_json(
            fake_user(user_id=APPLICATION_ID, username="scenario-bot") | {"bot": True}
        )

    async def __application_info(self, request: web.Request) -> web.Response:
        await self.__record(request)
        return discord_json(
            {
                "id": str(APPLICATION_ID),
                "name": "scenario-bot",
                "description": "",
                "icon": None,
                "bot_public": False,
                "bot_require_code_grant": False,
                "verify_key": "0" * 64,
                "owner": fake_user(user_id=USER_ID, username="scenario-owner"),
            }
        )

    async def __overwrite_guild_commands(self, request: web.Request) -> web.Response:
        recorded = await self.__record(request)
        guild_id = int(request.match_info["guild_id"])
        commands = [
            command
            | {
                "id": str(next(self.__snowflakes)),
                "application_id": request.match_info["application_id"],
                "guild_id": str(guild_id),
                "version": str(next(self.__snowflakes)),
            }
            for command in recorded.body
        ]
        self.__commands_by_guild[guild_id] = commands
        return discord_json(commands)

    async def __interaction_callback(self, request: web.Request) -> web.Response:
        recorded = await self.__record(request)
        interaction_id = int(request.match_info["interaction_id"])
        self.__callbacks.setdefault(interaction_id, recorded)
        self.__callback_events[interaction_id].set()
        # Minimum discord.py accepts for ?with_response=1; no "resource" means no message object.
        return discord_json({"interaction": {"id": str(interaction_id)}})

    async def __create_message(self, request: web.Request) -> web.Response:
        channel_id = int(request.match_info["channel_id"])
        sent = await self.__read_message_request(request=request)
        if sent.unexpected_parts:
            return unexpected_parts_response(unexpected_parts=sent.unexpected_parts)
        content: str = sent.payload.get("content") or ""
        message_id = next(self.__snowflakes)
        async with self.__message_posted:
            self.__channel_messages[channel_id].append(
                ChannelMessage(content=content, files=sent.files)
            )
            self.__message_posted.notify_all()
        return discord_json(
            message_object(
                message_id=message_id,
                channel_id=channel_id,
                content=content,
                components=sent.payload.get("components") or [],
                attachments=[
                    {
                        "id": str(next(self.__snowflakes)),
                        "filename": filename,
                        "size": len(file_bytes),
                        "url": f"{self.base_url}/attachments/{filename}",
                        "proxy_url": f"{self.base_url}/attachments/{filename}",
                    }
                    for filename, file_bytes in sent.files.items()
                ],
            )
        )

    async def __edit_original_response(self, request: web.Request) -> web.Response:
        """The deferred reply's message; one id per interaction token, kept across edits."""
        token = request.match_info["token"]
        sent = await self.__read_message_request(request=request)
        if sent.unexpected_parts:
            return unexpected_parts_response(unexpected_parts=sent.unexpected_parts)
        previous = self.__original_responses.get(token)
        message = message_object(
            message_id=(int(previous["id"]) if previous else next(self.__snowflakes)),
            channel_id=CHANNEL_ID,
            content=(
                sent.payload.get("content") or ""
                if previous is None or "content" in sent.payload
                else previous["content"]
            ),
            components=(
                sent.payload.get("components") or []
                if previous is None or "components" in sent.payload
                else previous["components"]
            ),
            attachments=[],
        )
        async with self.__original_response_edited:
            self.__original_responses[token] = message
            self.__original_response_edited.notify_all()
        return discord_json(message)

    async def __create_followup(self, request: web.Request) -> web.Response:
        sent = await self.__read_message_request(request=request)
        if sent.unexpected_parts:
            return unexpected_parts_response(unexpected_parts=sent.unexpected_parts)
        return discord_json(
            message_object(
                message_id=next(self.__snowflakes),
                channel_id=CHANNEL_ID,
                content=sent.payload.get("content") or "",
                components=sent.payload.get("components") or [],
                attachments=[],
            )
        )

    async def __read_message_request(self, *, request: web.Request) -> MessageRequest:
        """Read and record a message body; a body with unexpected parts is also unknown."""
        if request.content_type == MULTIPART_CONTENT_TYPE:
            sent = await read_multipart_message(request=request)
        else:
            sent = MessageRequest(
                payload=await request.json(), files={}, unexpected_parts=[]
            )
        recorded = RecordedRequest(
            method=request.method,
            path=request.path,
            query=dict(request.query),
            body=sent.payload,
        )
        self.__requests.append(recorded)
        if sent.unexpected_parts:
            # Fails the scenario at teardown.
            self.__unknown_requests.append(recorded)
        return sent

    async def __unknown_route(self, request: web.Request) -> web.Response:
        recorded = await self.__record(request)
        self.__unknown_requests.append(recorded)
        # 404, not 5xx: discord.py retries server errors.
        return discord_json(
            {"message": "scenario fake: unknown route", "code": 0}, status=404
        )


def unexpected_parts_response(*, unexpected_parts: list[str | None]) -> web.Response:
    # 400, not 5xx, which discord.py retries.
    return discord_json(
        {
            "message": f"scenario fake: unexpected parts {unexpected_parts}",
            "code": 0,
        },
        status=400,
    )


async def read_multipart_message(*, request: web.Request) -> MessageRequest:
    """discord.py's file upload: a `payload_json` part, then `files[N]` parts.

    Unexpected parts are the names of any other parts.
    """
    payload: dict[str, Any] = {}
    files: dict[str, bytes] = {}
    unexpected_parts: list[str | None] = []
    reader = await request.multipart()
    async for part in reader:
        if not isinstance(part, BodyPartReader):
            unexpected_parts.append("<nested multipart>")
        elif part.name == PAYLOAD_JSON_PART:
            payload = json.loads(await part.text())
        elif part.filename is not None:
            files[part.filename] = bytes(await part.read())
        else:
            unexpected_parts.append(part.name)
    return MessageRequest(
        payload=payload, files=files, unexpected_parts=unexpected_parts
    )
