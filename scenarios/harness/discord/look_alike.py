"""The server's side of the look-alike page: its files, what it shows, what it sends.

The page is sent its whole state over a websocket at every change, with a revision
number that rises each time.
"""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

from aiohttp import web

from scenarios.harness.discord.gateway import CHANNEL, GUILD
from scenarios.harness.discord.rules import MODAL_INTERACTION
from scenarios.harness.discord.state import (
    BOT_USER,
    OWNER_USER,
    Interaction,
    Message,
    message_object,
)
from scenarios.harness.errors import ScenarioHarnessError

PAGE_DIRECTORY = Path(__file__).parent / "page"
# Served path -> file and its content type.
PAGE_FILES = {
    "/": ("index.html", "text/html"),
    "/page.css": ("page.css", "text/css"),
    "/page.js": ("page.js", "text/javascript"),
}
SOCKET_PATH = "/page-socket"
ATTACHMENTS_PATH = "/attachments"
# Markup that slipped into the page could still load and run nothing.
CONTENT_SECURITY_POLICY = (
    "default-src 'none'; script-src 'self'; style-src 'self';"
    " connect-src 'self'; img-src data:"
)
NAMES = {
    "server": GUILD["name"],
    "channel": CHANNEL["name"],
    "bot": BOT_USER["username"],
    "owner": OWNER_USER["username"],
}


class SendInteraction(Protocol):
    async def __call__(
        self,
        *,
        interaction_type: int,
        data: dict[str, Any],
        message_id: int | None,
        command_label: str | None,
    ) -> Interaction: ...


@dataclass(slots=True, kw_only=True)
class OpenModal:
    interaction_id: int  # which it answered
    message_id: int | None  # the message its button or select is on
    data: dict[str, Any]
    failed_interaction_id: int | None = None


def page_handler(*, body: bytes, content_type: str) -> Any:
    async def serve(_request: web.Request) -> web.Response:
        return web.Response(
            body=body,
            content_type=content_type,
            charset="utf-8",
            headers={"Content-Security-Policy": CONTENT_SECURITY_POLICY},
        )

    return serve


class LookAlikePage:
    """Holds what the page shows, which is only what the bot has been answered about."""

    def __init__(
        self,
        *,
        send_interaction: SendInteraction,
        report_problem: Callable[[str], None],
    ) -> None:
        self.__send_interaction = send_interaction
        self.__report_problem = report_problem
        self.__revision = 0
        self.__next_change = asyncio.Event()
        self.__sockets: set[web.WebSocketResponse] = set()
        self.__commands: list[dict[str, Any]] = []
        self.__messages: dict[int, Message] = {}
        self.__failed_commands: list[Interaction] = []
        self.__failed_interaction_ids: dict[int, int] = {}  # by message id
        self.__modal: OpenModal | None = None
        self.__interactions: dict[int, Interaction] = {}  # by interaction number

    def add_routes(self, router: web.UrlDispatcher) -> None:
        for path, (filename, content_type) in PAGE_FILES.items():
            body = (PAGE_DIRECTORY / filename).read_bytes()
            router.add_get(path, page_handler(body=body, content_type=content_type))
        router.add_get(SOCKET_PATH, self.__serve_socket)
        router.add_get(
            f"{ATTACHMENTS_PATH}/{{message_id}}/{{filename}}", self.__serve_attachment
        )

    async def close(self) -> None:
        for socket in list(self.__sockets):
            await socket.close()

    @property
    def revision(self) -> int:
        """The number of the state the page is to show now."""
        return self.__revision

    @property
    def next_change(self) -> asyncio.Event:
        """Set at the next change; read it before looking at what may change."""
        return self.__next_change

    @property
    def messages(self) -> list[Message]:
        return list(self.__messages.values())

    def has_message(self, message_id: int) -> bool:
        return message_id in self.__messages

    def message(self, message_id: int) -> Message:
        return self.__messages[message_id]

    def interaction(self, interaction_number: int) -> Interaction | None:
        """By the page's own number for it, once the bot has been sent it."""
        return self.__interactions.get(interaction_number)

    def announce_change(self) -> None:
        self.__revision += 1
        changed, self.__next_change = self.__next_change, asyncio.Event()
        changed.set()

    def show_commands(self, commands: list[dict[str, Any]]) -> None:
        self.__commands = commands
        self.announce_change()

    def show_message(self, *, message: Message, closes_modal: bool = False) -> None:
        self.__messages[message.id] = message
        if closes_modal:
            self.__modal = None
        self.announce_change()

    def remove_message(self, message_id: int) -> None:
        del self.__messages[message_id]
        self.__failed_interaction_ids.pop(message_id, None)
        self.announce_change()

    def open_modal(self, *, interaction: Interaction, data: dict[str, Any]) -> None:
        self.__modal = OpenModal(
            interaction_id=interaction.id,
            message_id=None if interaction.message is None else interaction.message.id,
            data=data,
        )
        self.announce_change()

    def show_failure(self, interaction: Interaction) -> None:
        """Show that the bot did not answer, where the owner started the interaction."""
        if interaction.type == MODAL_INTERACTION and self.__modal is not None:
            self.__modal.failed_interaction_id = interaction.id
        elif interaction.message is not None:
            self.__failed_interaction_ids[interaction.message.id] = interaction.id
        else:
            self.__failed_commands.append(interaction)
        self.announce_change()

    async def __serve_attachment(self, request: web.Request) -> web.Response:
        message = self.__messages.get(int(request.match_info["message_id"]))
        filename = request.match_info["filename"]
        if message is None or filename not in message.files:
            raise ScenarioHarnessError("no such attachment")
        return web.Response(
            body=message.files[filename],
            content_type="application/octet-stream",
            headers={"Content-Disposition": "attachment"},
        )

    async def __serve_socket(self, request: web.Request) -> web.WebSocketResponse:
        socket = web.WebSocketResponse()
        await socket.prepare(request)
        self.__sockets.add(socket)
        sending = asyncio.create_task(self.__send_states(socket))
        try:
            async for frame in socket:
                # Nothing may be raised here: the websocket is the answer.
                try:
                    await self.__receive(frame.json())
                except Exception as error:
                    self.__report_problem(f"page: {type(error).__name__}: {error}")
        finally:
            sending.cancel()
            self.__sockets.discard(socket)
        return socket

    async def __send_states(self, socket: web.WebSocketResponse) -> None:
        while not socket.closed:
            changed = self.__next_change
            try:
                await socket.send_json(self.__state())
            except ConnectionError:
                return
            except Exception as error:
                self.__report_problem(f"page: {type(error).__name__}: {error}")
                return
            await changed.wait()

    async def __receive(self, received: dict[str, Any]) -> None:
        if "problem" in received:
            self.__report_problem(f"page: {received['problem']}")
            return
        message_id = (
            None if received["message_id"] is None else int(received["message_id"])
        )
        # A new attempt takes away the word of the failed one.
        if message_id is not None:
            self.__failed_interaction_ids.pop(message_id, None)
        if self.__modal is not None:
            self.__modal.failed_interaction_id = None
        interaction_number = received["interaction_number"]
        self.__interactions[interaction_number] = await self.__send_interaction(
            interaction_type=received["type"],
            data=received["data"],
            message_id=message_id,
            command_label=received["command_label"],
        )
        self.announce_change()

    def __state(self) -> dict[str, Any]:
        """What page.js draws; ids are texts, since they outgrow its numbers."""
        entries = {
            message.id: self.__message_entry(message)
            for message in self.__messages.values()
        } | {
            interaction.id: {
                "id": str(interaction.id),
                "command": interaction.command_label,
                "message": None,
                "failed_interaction": str(interaction.id),
            }
            for interaction in self.__failed_commands
        }
        return {
            "revision": self.__revision,
            "names": NAMES,
            "commands": self.__commands,
            "entries": [entries[entry_id] for entry_id in sorted(entries)],
            "modal": self.__modal_state(),
        }

    def __message_entry(self, message: Message) -> dict[str, Any]:
        return {
            "id": str(message.id),
            "command": message.command_label,
            "message": message_object(
                message=message, attachments_url=ATTACHMENTS_PATH
            ),
            "from_interaction": message.from_interaction,
            "failed_interaction": text_id(
                self.__failed_interaction_ids.get(message.id)
            ),
        }

    def __modal_state(self) -> dict[str, Any] | None:
        if self.__modal is None:
            return None
        return {
            "id": str(self.__modal.interaction_id),
            "message_id": text_id(self.__modal.message_id),
            "data": self.__modal.data,
            "failed_interaction": text_id(self.__modal.failed_interaction_id),
        }


def text_id(snowflake: int | None) -> str | None:
    return None if snowflake is None else str(snowflake)
