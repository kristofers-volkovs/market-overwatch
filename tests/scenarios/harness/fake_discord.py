"""Local stand-in for the Discord REST API: answers what the bot needs, records everything."""

import asyncio
import contextlib
import itertools
import json
import socket
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from aiohttp import web

from tests.scenarios.harness.errors import ScenarioHarnessError
from tests.scenarios.harness.ids import APPLICATION_ID, USER_ID

API_PREFIX = "/api/v10"
FIRST_GENERATED_SNOWFLAKE = 910000000000000001
JSON_CONTENT_TYPE = "application/json"


@dataclass(frozen=True, slots=True, kw_only=True)
class RecordedRequest:
    method: str
    path: str
    query: Mapping[str, str]
    body: Any


def discord_json(payload: Any, *, status: int = 200) -> web.Response:
    # discord.py only decodes a body whose content-type is exactly "application/json".
    return web.Response(
        body=json.dumps(payload).encode(),
        status=status,
        content_type=JSON_CONTENT_TYPE,
    )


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
        application.router.add_route("*", "/{path:.*}", self.__unknown_route)

        listening_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        listening_socket.bind(("127.0.0.1", 0))
        self.__port = listening_socket.getsockname()[1]
        self.__runner = web.AppRunner(application)
        await self.__runner.setup()
        await web.SockSite(self.__runner, listening_socket).start()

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

    async def __unknown_route(self, request: web.Request) -> web.Response:
        recorded = await self.__record(request)
        self.__unknown_requests.append(recorded)
        # 404, not 5xx: discord.py retries server errors.
        return discord_json(
            {"message": "scenario fake: unknown route", "code": 0}, status=404
        )
