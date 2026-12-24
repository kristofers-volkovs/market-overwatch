import asyncio
import io
import re
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import timedelta
from typing import Any

import aiohttp
import discord
import pytest
from discord import app_commands
from discord.ext import commands

from scenarios.harness.app import BootedApp, run_booted_app, wait_for_handlers
from scenarios.harness.discord import server as server_module
from scenarios.harness.discord.server import FakeDiscordServer
from scenarios.harness.discord.state import Interaction, Message
from scenarios.harness.errors import ScenarioHarnessError
from scenarios.harness.ids import APPLICATION_ID, CHANNEL_ID, GUILD_ID
from src.configs import Settings

SLASH_COMMAND = 2
COMPONENT = 3
MODAL_SUBMIT = 5
BUTTON = 2
SUPPRESS_EMBEDS = 4
EPHEMERAL = 64
TOO_LONG = "x" * 2001
# A guard: the bot answers within milliseconds.
HANDLER_TIMEOUT_SECONDS = 5.0

type BotInteraction = discord.Interaction[discord.Client]
type Act = Callable[[BotInteraction], Awaitable[Any]]
type Send = Callable[[BotInteraction, str], Awaitable[Any]]


class ActCog(commands.Cog):
    """A throwaway /act command that does what the test tells it to."""

    def __init__(self, *, act: Act) -> None:
        self.__act = act
        self.finished = asyncio.Event()

    @app_commands.command(name="act", description="Throwaway.")
    async def act(self, interaction: BotInteraction) -> None:
        try:
            await self.__act(interaction)
        finally:
            self.finished.set()


class ActView(discord.ui.View):
    """A button that does what the test tells it to."""

    def __init__(self, *, act: Act) -> None:
        super().__init__()
        self.__act = act
        self.finished = asyncio.Event()

    @discord.ui.button(label="Act")
    async def act(
        self, interaction: BotInteraction, _button: discord.ui.Button[discord.ui.View]
    ) -> None:
        try:
            await self.__act(interaction)
        finally:
            self.finished.set()


class NameModal(discord.ui.Modal, title="Name"):
    """A modal whose submit does what the test tells it to."""

    def __init__(self, *, act: Act) -> None:
        super().__init__(custom_id="name")
        self.add_item(discord.ui.TextInput(label="Name", custom_id="input"))
        self.__act = act

    async def on_submit(self, interaction: BotInteraction, /) -> None:
        await self.__act(interaction)


async def wait_for_handler(finished: asyncio.Event) -> None:
    async with asyncio.timeout(HANDLER_TIMEOUT_SECONDS):
        await finished.wait()


async def send_command(*, app: BootedApp, name: str) -> Interaction:
    [command] = [command for command in app.server.commands if command["name"] == name]
    return await app.server.interact(
        interaction_type=SLASH_COMMAND,
        data={
            "id": command["id"],
            "name": name,
            "type": 1,
            "guild_id": str(GUILD_ID),
            "options": [],
        },
        command_label=f"/{name}",
    )


async def sync_act(*, app: BootedApp, act: Act) -> ActCog:
    cog = ActCog(act=act)
    await app.bot.add_cog(cog)
    guild = discord.Object(id=GUILD_ID)
    app.bot.tree.copy_global_to(guild=guild)
    await app.bot.tree.sync(guild=guild)
    return cog


async def run_command(*, app: BootedApp, act: Act) -> Interaction:
    """/act, until its callback has returned."""
    cog = await sync_act(app=app, act=act)
    interaction = await send_command(app=app, name="act")
    await wait_for_handler(cog.finished)
    return interaction


async def send_prompt(*, app: BootedApp, view: ActView) -> Message:
    """An ephemeral message `prompt` with the view's button."""

    async def reply_with_view(interaction: BotInteraction) -> None:
        await interaction.response.send_message("prompt", view=view, ephemeral=True)

    prompt = (await run_command(app=app, act=reply_with_view)).message
    assert prompt is not None
    return prompt


async def send_press(*, app: BootedApp, prompt: Message) -> Interaction:
    """Press the prompt's button, until the press is answered."""
    return await app.server.interact(
        interaction_type=COMPONENT,
        data={
            "custom_id": prompt.components[0]["components"][0]["custom_id"],
            "component_type": BUTTON,
        },
        message_id=prompt.id,
    )


async def press(*, app: BootedApp, prompt: Message, view: ActView) -> Interaction:
    """Press the prompt's button, until its callback has returned."""
    view.finished.clear()
    interaction = await send_press(app=app, prompt=prompt)
    await wait_for_handler(view.finished)
    return interaction


async def submit_name(*, app: BootedApp, prompt: Message) -> Interaction:
    """Submit the open NameModal, until it is answered."""
    text_input = {"type": 4, "custom_id": "input", "value": "x"}
    return await app.server.interact(
        interaction_type=MODAL_SUBMIT,
        data={
            "custom_id": "name",
            "components": [{"type": 1, "components": [text_input]}],
        },
        message_id=prompt.id,
    )


async def press_button(*, app: BootedApp, act: Act) -> tuple[Message, Interaction]:
    """Send a prompt whose button acts, and press it."""
    view = ActView(act=act)
    prompt = await send_prompt(app=app, view=view)
    return prompt, await press(app=app, prompt=prompt, view=view)


async def refused(sending: Awaitable[Any]) -> discord.HTTPException:
    """The error Discord's refusal of the request becomes in discord.py."""
    with pytest.raises(discord.HTTPException) as raised:
        await sending
    return raised.value


@asynccontextmanager
async def running_server(
    *, acknowledge_seconds: float = 3.0
) -> AsyncGenerator[FakeDiscordServer]:
    """The fake without a bot."""
    server = FakeDiscordServer(acknowledge_seconds=acknowledge_seconds)
    await server.start()
    try:
        yield server
    finally:
        await server.stop()


@pytest.fixture
async def lone_server() -> AsyncIterator[FakeDiscordServer]:
    async with running_server() as server:
        yield server


async def test_last_callback_type_before_any_interaction(
    lone_server: FakeDiscordServer,
) -> None:
    assert lone_server.last_callback_type is None


async def test_command_arrives_over_the_gateway(booted_app: BootedApp) -> None:
    interaction = await send_command(app=booted_app, name="ping")
    assert interaction.callback_type == 4
    [message] = booted_app.server.messages
    assert interaction.message is message
    assert message.content.startswith("Pong!")
    assert re.search(r"^Gateway latency: \d+ ms$", message.content, re.MULTILINE)
    assert message.ephemeral
    assert message.command_label == "/ping"
    assert message.from_interaction
    assert booted_app.server.channel_posts == []


async def test_edit_changes_the_same_message(booted_app: BootedApp) -> None:
    seen: list[tuple[int, str, bool]] = []

    def see() -> None:
        [message] = booted_app.server.messages
        seen.append((message.id, message.content, message.loading))

    async def defer_and_edit(interaction: BotInteraction) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        see()
        await interaction.edit_original_response(
            content="first", view=ActView(act=defer_and_edit)
        )
        see()
        await interaction.edit_original_response(view=None)
        see()

    interaction = await run_command(app=booted_app, act=defer_and_edit)
    message = interaction.message
    assert message is not None
    assert seen == [
        (message.id, "", True),
        (message.id, "first", False),
        (message.id, "first", False),
    ]
    assert message.components == []
    assert message.ephemeral


async def test_late_reply_is_refused(scenario_settings: Settings) -> None:
    release = asyncio.Event()
    late_errors: list[discord.HTTPException] = []

    async def reply_late(interaction: BotInteraction) -> None:
        await release.wait()
        late_errors.append(await refused(interaction.response.send_message("too late")))

    async with run_booted_app(
        settings=scenario_settings, acknowledge_seconds=0.05
    ) as app:
        cog = await sync_act(app=app, act=reply_late)
        with app.server.expecting_problem(match="/act was not answered within 0.05"):
            interaction = await send_command(app=app, name="act")
        assert interaction.expired
        release.set()
        await wait_for_handler(cog.finished)
        [error] = late_errors
        assert (error.status, error.code) == (404, 10062)
        assert len(app.server.problems) == 1
        assert app.server.messages == []


async def test_second_reply_is_refused(booted_app: BootedApp) -> None:
    errors: list[discord.HTTPException] = []

    async def reply_twice(interaction: BotInteraction) -> None:
        await interaction.response.send_message("first")
        # discord.py stops a second reply itself, unless it is made to forget the first.
        interaction.response._response_type = None
        errors.append(await refused(interaction.response.send_message("second")))

    with booted_app.server.expecting_problem(match="40060"):
        await run_command(app=booted_app, act=reply_twice)
    [error] = errors
    assert (error.status, error.code) == (400, 40060)
    assert error.text == "Interaction has already been acknowledged."
    assert [message.content for message in booted_app.server.messages] == ["first"]


async def reply_first(interaction: BotInteraction, text: str) -> None:
    await interaction.response.send_message(text)


async def edit_message(interaction: BotInteraction, text: str) -> None:
    await interaction.response.edit_message(content=text)


async def edit_original_response(interaction: BotInteraction, text: str) -> None:
    await interaction.response.defer()
    await interaction.edit_original_response(content=text)


async def follow_up(interaction: BotInteraction, text: str) -> None:
    await interaction.response.defer()
    await interaction.followup.send(text)


async def post_in_channel(interaction: BotInteraction, text: str) -> None:
    await interaction.response.defer()
    await interaction.client.get_partial_messageable(CHANNEL_ID).send(text)


@pytest.mark.parametrize(
    ("send", "error_place"),
    [
        pytest.param(reply_first, "data.content", id="first reply"),
        pytest.param(edit_message, "data.content", id="edit_message"),
        pytest.param(edit_original_response, "content", id="edit_original_response"),
        pytest.param(follow_up, "content", id="followup.send"),
        pytest.param(post_in_channel, "content", id="channel.send"),
    ],
)
async def test_over_long_text_is_refused_on_every_route(
    booted_app: BootedApp, send: Send, error_place: str
) -> None:
    errors: list[discord.HTTPException] = []

    async def send_too_long(interaction: BotInteraction) -> None:
        errors.append(await refused(send(interaction, TOO_LONG)))
        if not interaction.response.is_done():
            await interaction.response.defer()

    with booted_app.server.expecting_problem(match="Must be 2000 or fewer in length"):
        prompt, _ = await press_button(app=booted_app, act=send_too_long)
    [error] = errors
    assert (error.status, error.code) == (400, 50035)
    assert f"In {error_place}: Must be 2000 or fewer in length." in str(error)
    assert booted_app.server.messages == [prompt]
    assert prompt.content == "prompt"


async def test_refused_modal_names_the_field_under_data(booted_app: BootedApp) -> None:
    errors: list[discord.HTTPException] = []

    async def open_untitled_modal(interaction: BotInteraction) -> None:
        modal = NameModal(act=open_untitled_modal)
        modal.title = ""
        errors.append(await refused(interaction.response.send_modal(modal)))
        await interaction.response.defer()

    with booted_app.server.expecting_problem(match="50035"):
        await press_button(app=booted_app, act=open_untitled_modal)
    [error] = errors
    assert (error.status, error.code) == (400, 50035)
    assert "In data.title: Must be between 1 and 45 in length." in str(error)


async def test_refused_reply_left_unanswered_is_one_problem(
    scenario_settings: Settings,
) -> None:
    async def reply_too_long(interaction: BotInteraction) -> None:
        await refused(interaction.response.send_message(TOO_LONG))

    async with run_booted_app(
        settings=scenario_settings, acknowledge_seconds=0.5
    ) as app:
        with app.server.expecting_problem(match="2000 or fewer"):
            interaction = await run_command(app=app, act=reply_too_long)
        assert interaction.expired
        assert len(app.server.problems) == 1


async def test_follow_up_is_a_new_message(booted_app: BootedApp) -> None:
    async def reply_and_follow_up(interaction: BotInteraction) -> None:
        await interaction.response.send_message("reply")
        await interaction.followup.send("follow-up", ephemeral=True)

    await run_command(app=booted_app, act=reply_and_follow_up)
    reply, followed = booted_app.server.messages
    assert (reply.content, reply.ephemeral) == ("reply", False)
    assert (followed.content, followed.ephemeral) == ("follow-up", True)
    assert followed.from_interaction
    assert followed.command_label is None
    assert followed.id != reply.id


async def test_follow_up_to_a_deferred_reply_fills_it(booted_app: BootedApp) -> None:
    async def defer_and_follow_up(interaction: BotInteraction) -> None:
        await interaction.response.defer(ephemeral=False, thinking=True)
        await interaction.followup.send("filled", ephemeral=True)

    await run_command(app=booted_app, act=defer_and_follow_up)
    [message] = booted_app.server.messages
    assert (message.content, message.loading, message.ephemeral) == (
        "filled",
        False,
        False,
    )


async def test_type_6_leaves_the_message_as_it_was(booted_app: BootedApp) -> None:
    async def acknowledge(interaction: BotInteraction) -> None:
        await interaction.response.defer()

    prompt, interaction = await press_button(app=booted_app, act=acknowledge)
    assert interaction.callback_type == 6
    assert interaction.message is prompt
    assert booted_app.server.messages == [prompt]
    assert prompt.content == "prompt"
    assert len(prompt.components) == 1
    assert (prompt.ephemeral, prompt.loading) == (True, False)


async def test_modal_opens_and_its_submit_edits_the_message(
    booted_app: BootedApp,
) -> None:
    submitted = asyncio.Event()

    async def edit(interaction: BotInteraction) -> None:
        await interaction.response.edit_message(content="submitted")
        submitted.set()

    async def open_modal(interaction: BotInteraction) -> None:
        await interaction.response.send_modal(NameModal(act=edit))

    prompt, opening = await press_button(app=booted_app, act=open_modal)
    assert opening.callback_type == 9
    submitting = await submit_name(app=booted_app, prompt=prompt)
    await wait_for_handler(submitted)
    assert submitting.callback_type == 7
    assert prompt.content == "submitted"


async def test_answers_components_as_discord_does(booted_app: BootedApp) -> None:
    async def send_components(interaction: BotInteraction) -> None:
        view = discord.ui.View()
        view.add_item(discord.ui.Button(label="On", custom_id="on"))
        view.add_item(discord.ui.Button(label="Off", custom_id="off", disabled=True))
        view.add_item(
            discord.ui.Select(
                custom_id="pick",
                options=[
                    discord.SelectOption(label="One", default=True),
                    discord.SelectOption(label="Two"),
                ],
            )
        )
        await interaction.response.send_message("components", view=view)

    await run_command(app=booted_app, act=send_components)
    [sent] = booted_app.server.sent_messages
    sent_button = sent.payload["components"][0]["components"][0]
    assert sent_button["disabled"] is False
    sent_select = sent.payload["components"][1]["components"][0]
    assert "required" in sent_select
    assert sent_select["options"][1]["default"] is False

    buttons, selects = sent.answer["components"]
    on, off = buttons["components"]
    [select] = selects["components"]
    components = [buttons, on, off, selects, select]
    assert [component["id"] for component in components] == [1, 2, 3, 4, 5]
    assert "disabled" not in on
    assert off["disabled"] is True
    assert "disabled" not in select
    assert "required" not in select
    assert select["options"] == [
        {"label": "One", "value": "One", "default": True},
        {"label": "Two", "value": "Two"},
    ]


async def test_edit_that_would_leave_nothing_is_refused(booted_app: BootedApp) -> None:
    errors: list[discord.HTTPException] = []

    async def blank(interaction: BotInteraction) -> None:
        errors.append(
            await refused(interaction.response.edit_message(content="", view=None))
        )
        await interaction.response.edit_message(content="")

    with booted_app.server.expecting_problem(match="50006"):
        prompt, _ = await press_button(app=booted_app, act=blank)
    assert [error.code for error in errors] == [50006]
    # The buttons alone are enough.
    assert prompt.content == ""
    assert len(prompt.components) == 1


async def test_edit_keeps_the_files_it_does_not_name(booted_app: BootedApp) -> None:
    async def send_file_and_blank(interaction: BotInteraction) -> None:
        await interaction.response.send_message(
            "file", file=discord.File(io.BytesIO(b"a,b\n"), filename="x.csv")
        )
        await interaction.edit_original_response(content=None)

    interaction = await run_command(app=booted_app, act=send_file_and_blank)
    assert interaction.message is not None
    assert interaction.message.content == ""
    assert interaction.message.files == {"x.csv": b"a,b\n"}


async def test_edit_removes_the_files_it_leaves_off_its_list(
    booted_app: BootedApp,
) -> None:
    async def replace_file(interaction: BotInteraction) -> None:
        await interaction.response.send_message(
            "file", file=discord.File(io.BytesIO(b"old"), filename="old.csv")
        )
        await interaction.edit_original_response(
            attachments=[discord.File(io.BytesIO(b"new"), filename="new.csv")]
        )

    interaction = await run_command(app=booted_app, act=replace_file)
    assert interaction.message is not None
    assert interaction.message.files == {"new.csv": b"new"}


async def test_edit_sets_and_clears_suppress_embeds(booted_app: BootedApp) -> None:
    suppress = True

    async def edit(interaction: BotInteraction) -> None:
        await interaction.response.edit_message(content="new", suppress_embeds=suppress)

    view = ActView(act=edit)
    prompt = await send_prompt(app=booted_app, view=view)
    await press(app=booted_app, prompt=prompt, view=view)
    assert prompt.flags == EPHEMERAL | SUPPRESS_EMBEDS
    suppress = False
    await press(app=booted_app, prompt=prompt, view=view)
    assert prompt.flags == EPHEMERAL


async def test_channel_post_with_a_file(booted_app: BootedApp) -> None:
    channel = booted_app.bot.get_partial_messageable(CHANNEL_ID)
    sent = await channel.send(
        "hello", file=discord.File(io.BytesIO(b"a,b\n"), filename="x.csv")
    )
    [post] = booted_app.server.channel_posts
    assert (post.id, post.content) == (sent.id, "hello")
    assert post.files == {"x.csv": b"a,b\n"}
    assert not post.from_interaction
    assert [attachment.filename for attachment in sent.attachments] == ["x.csv"]


async def test_channel_post_without_a_file(booted_app: BootedApp) -> None:
    await booted_app.bot.get_partial_messageable(CHANNEL_ID).send("  plain\n")
    [post] = booted_app.server.channel_posts
    assert (post.content, post.files) == ("plain", {})


async def test_what_the_fake_does_not_know_is_a_problem(booted_app: BootedApp) -> None:
    channel = booted_app.bot.get_partial_messageable(CHANNEL_ID)
    with booted_app.server.expecting_problem(match=r"unsupported.*embeds"):
        await refused(channel.send(embed=discord.Embed(title="x")))
    with booted_app.server.expecting_problem(match="Unknown Channel"):
        error = await refused(booted_app.bot.get_partial_messageable(1).send("x"))
    assert (error.status, error.code) == (404, 10003)
    assert booted_app.server.messages == []


async def test_unknown_callback_type_is_a_problem(
    lone_server: FakeDiscordServer,
) -> None:
    async with aiohttp.ClientSession() as client:
        gateway = await connect_as_a_bot(client=client, server=lone_server)
        interacting = asyncio.create_task(
            lone_server.interact(interaction_type=SLASH_COMMAND, data={})
        )
        callback, _ = await receive_interaction(gateway=gateway, server=lone_server)
        with lone_server.expecting_problem(match="unknown callback type 8"):
            async with client.post(callback, json={"type": 8}) as response:
                assert response.status == 400
        with lone_server.expecting_problem(match="type 7 cannot answer"):
            async with client.post(callback, json={"type": 7}) as response:
                assert response.status == 400
        without_response = callback.removesuffix("?with_response=1")
        with lone_server.expecting_problem(match="without with_response"):
            async with client.post(without_response, json={"type": 5}) as response:
                assert response.status == 400
        async with client.post(callback, json={"type": 5}) as response:
            assert response.status == 200
        assert (await interacting).callback_type == 5
        await gateway.close()


async def connect_as_a_bot(
    *, client: aiohttp.ClientSession, server: FakeDiscordServer
) -> aiohttp.ClientWebSocketResponse:
    gateway = await client.ws_connect(server.gateway_url)
    hello = await gateway.receive_json()
    assert (hello["op"], hello["d"]) == (10, {"heartbeat_interval": 41250})
    await gateway.send_json({"op": 1, "d": None})
    assert (await gateway.receive_json())["op"] == 11
    assert not server.connected.is_set()
    await gateway.send_json({"op": 2, "d": {}})
    ready = await gateway.receive_json()
    assert (ready["t"], ready["s"]) == ("READY", 1)
    assert ready["d"]["resume_gateway_url"] == server.gateway_url
    created = await gateway.receive_json()
    assert (created["t"], created["s"]) == ("GUILD_CREATE", 2)
    await server.connected.wait()
    return gateway


async def receive_interaction(
    *, gateway: aiohttp.ClientWebSocketResponse, server: FakeDiscordServer
) -> tuple[str, str]:
    """The addresses an interaction is replied to at, and its reply edited at."""
    event = (await gateway.receive_json())["d"]
    token = event["token"]
    return (
        f"{server.base_url}/interactions/{event['id']}/{token}/callback?with_response=1",
        f"{server.base_url}/webhooks/{APPLICATION_ID}/{token}/messages/@original",
    )


async def test_deadline_outlives_a_cancelled_caller() -> None:
    async with (
        running_server(acknowledge_seconds=0.05) as server,
        aiohttp.ClientSession() as client,
    ):
        gateway = await connect_as_a_bot(client=client, server=server)
        interacting = asyncio.create_task(
            server.interact(
                interaction_type=SLASH_COMMAND, data={}, command_label="/first"
            )
        )
        # The caller's first step starts the deadline. Cancelled in the very next one, it
        # is gone before the deadline can pass, however slow the machine.
        await asyncio.sleep(0)
        interacting.cancel()
        callback, original = await receive_interaction(gateway=gateway, server=server)
        # Its deadline is later than the first one's.
        later = await server.interact(
            interaction_type=SLASH_COMMAND, data={}, command_label="/later"
        )
        assert interacting.cancelled()
        assert later.expired
        missed = [
            "interaction /first was not answered within 0.05 seconds",
            "interaction /later was not answered within 0.05 seconds",
        ]
        assert server.problems == missed

        # The late reply is that missed deadline; whatever follows it is not.
        for expected_count in (0, 1):
            async with client.post(callback, json={"type": 5}) as response:
                assert response.status == 404
                assert (await response.json())["code"] == 10062
            assert len(server.problems) == len(missed) + expected_count
        async with client.patch(original, json={"content": "x"}) as response:
            assert response.status == 404
        second_late_reply, edit = server.problems[len(missed) :]
        assert "10062" in second_late_reply
        assert "10015" in edit
        assert server.messages == []
        await gateway.close()


async def test_page_state_that_cannot_be_sent_is_a_problem() -> None:
    async with (
        running_server() as server,
        aiohttp.ClientSession() as client,
        client.ws_connect(f"{server.page_url}page-socket") as page,
    ):
        await page.receive_json()
        server.page.show_commands([{"name": object()}])
        async with asyncio.timeout(HANDLER_TIMEOUT_SECONDS):
            while not server.problems:
                await server.page.next_change.wait()
        [problem] = server.problems
        assert problem.startswith("page: TypeError: ")


async def test_stopping_ends_a_waiting_caller() -> None:
    async with (
        aiohttp.ClientSession() as client,
        running_server() as server,
    ):
        gateway = await connect_as_a_bot(client=client, server=server)
        interacting = asyncio.create_task(
            server.interact(interaction_type=SLASH_COMMAND, data={})
        )
        await receive_interaction(gateway=gateway, server=server)
        # The gateway closes when both sides have said so.
        await asyncio.gather(server.stop(), gateway.close())
        with pytest.raises(ScenarioHarnessError, match="stopped before any reply"):
            await interacting
        assert server.problems == []


@pytest.mark.parametrize(
    "frame",
    [
        pytest.param("nonsense", id="no JSON"),
        pytest.param("[1]", id="no object"),
        pytest.param('{"d": null}', id="no operation"),
        pytest.param(b"{}", id="binary"),
    ],
)
async def test_malformed_gateway_frame_closes_the_connection(
    lone_server: FakeDiscordServer, frame: str | bytes
) -> None:
    async with (
        aiohttp.ClientSession() as client,
        client.ws_connect(lone_server.gateway_url) as gateway,
    ):
        await gateway.receive_json()
        if isinstance(frame, bytes):
            await gateway.send_bytes(frame)
        else:
            await gateway.send_str(frame)
        closing = await gateway.receive()
        assert (closing.type, closing.data) == (aiohttp.WSMsgType.CLOSE, 4002)
    assert lone_server.unexpected_problems == [f"gateway: malformed frame {frame!r}"]


async def test_unknown_gateway_operation_is_a_problem(
    lone_server: FakeDiscordServer,
) -> None:
    async with (
        aiohttp.ClientSession() as client,
        client.ws_connect(lone_server.gateway_url) as gateway,
    ):
        await gateway.receive_json()
        await gateway.send_json({"op": 6, "d": {}})
        # Answered in order, so the operation before it has been read.
        await gateway.send_json({"op": 1, "d": None})
        await gateway.receive_json()
        assert lone_server.unexpected_problems == ["gateway: unknown operation 6"]


async def test_token_stops_working_after_its_lifetime(
    booted_app: BootedApp, monkeypatch: pytest.MonkeyPatch
) -> None:
    errors: list[discord.HTTPException] = []

    async def edit_too_late(interaction: BotInteraction) -> None:
        await interaction.response.send_message("reply")
        monkeypatch.setattr(server_module, "TOKEN_LIFETIME", timedelta(0))
        errors.append(await refused(interaction.edit_original_response(content="x")))

    with booted_app.server.expecting_problem(match="50027"):
        await run_command(app=booted_app, act=edit_too_late)
    assert [(error.status, error.code) for error in errors] == [(401, 50027)]


async def test_webhook_before_the_first_reply_is_refused(
    booted_app: BootedApp,
) -> None:
    errors: list[discord.HTTPException] = []

    async def follow_up_first(interaction: BotInteraction) -> None:
        errors.append(await refused(interaction.followup.send("early")))
        await interaction.response.send_message("reply")

    with booted_app.server.expecting_problem(match="10015"):
        await run_command(app=booted_app, act=follow_up_first)
    assert [(error.status, error.code) for error in errors] == [(404, 10015)]


async def test_command_error_is_kept_by_its_cause(booted_app: BootedApp) -> None:
    async def fail_after_replying(interaction: BotInteraction) -> None:
        await interaction.response.send_message("reply")
        raise RuntimeError("boom")

    await run_command(app=booted_app, act=fail_after_replying)
    [error] = booted_app.command_errors
    assert isinstance(error, RuntimeError)


async def test_error_in_a_callback_that_answered_is_a_problem(
    booted_app: BootedApp,
) -> None:
    async def edit_and_fail(interaction: BotInteraction) -> None:
        await interaction.response.edit_message(content="submitted")
        raise RuntimeError("modal boom")

    async def open_modal_and_fail(interaction: BotInteraction) -> None:
        await interaction.response.send_modal(NameModal(act=edit_and_fail))
        raise RuntimeError("button boom")

    server = booted_app.server
    with server.expecting_problem(match="^callback of ActView: .*button boom"):
        prompt, _ = await press_button(app=booted_app, act=open_modal_and_fail)
    with server.expecting_problem(match="^callback of NameModal: .*modal boom"):
        await submit_name(app=booted_app, prompt=prompt)
        await wait_for_handlers(timeout_seconds=HANDLER_TIMEOUT_SECONDS)


async def test_refusal_that_ends_a_callback_is_one_problem(
    booted_app: BootedApp,
) -> None:
    async def edit_too_long(interaction: BotInteraction) -> None:
        await interaction.response.defer()
        await interaction.edit_original_response(content=TOO_LONG)

    with booted_app.server.expecting_problem(match="2000 or fewer"):
        await press_button(app=booted_app, act=edit_too_long)
    assert len(booted_app.server.problems) == 1


async def test_unexpected_callback_error_fails_the_scenario(
    scenario_settings: Settings,
) -> None:
    async def answer_and_fail(interaction: BotInteraction) -> None:
        await interaction.response.defer()
        raise RuntimeError("boom")

    with pytest.raises(
        ScenarioHarnessError, match="callback of ActView: RuntimeError: boom"
    ):
        async with run_booted_app(settings=scenario_settings) as app:
            await press_button(app=app, act=answer_and_fail)


async def test_handlers_that_answer_and_hang_fail_the_scenario(
    scenario_settings: Settings,
) -> None:
    # Held here: Python may throw away a task that waits for something nobody holds.
    never = asyncio.Event()

    async def edit_and_hang(interaction: BotInteraction) -> None:
        await interaction.response.edit_message(content="submitted")
        await never.wait()

    async def open_modal_and_hang(interaction: BotInteraction) -> None:
        await interaction.response.send_modal(NameModal(act=edit_and_hang))
        await never.wait()

    async def send_prompt_and_hang(interaction: BotInteraction) -> None:
        view = ActView(act=open_modal_and_hang)
        await interaction.response.send_message("prompt", view=view)
        await never.wait()

    with pytest.raises(
        ScenarioHarnessError,
        match=r"still handling interactions after 0\.05 seconds: CommandTree-invoker,"
        r" discord-ui-modal-dispatch-\S+, discord-ui-view-dispatch-\S+$",
    ):
        async with run_booted_app(
            settings=scenario_settings, handlers_end_timeout_seconds=0.05
        ) as app:
            await sync_act(app=app, act=send_prompt_and_hang)
            prompt = (await send_command(app=app, name="act")).message
            assert prompt is not None
            await send_press(app=app, prompt=prompt)
            await submit_name(app=app, prompt=prompt)
            assert prompt.content == "submitted"


async def test_unexpected_problem_fails_the_scenario(
    scenario_settings: Settings,
) -> None:
    with pytest.raises(ScenarioHarnessError, match="Must be 2000 or fewer in length"):
        async with run_booted_app(settings=scenario_settings) as app:
            channel = app.bot.get_partial_messageable(CHANNEL_ID)
            await refused(channel.send(TOO_LONG))


async def test_failing_scenario_names_the_problems_too(
    scenario_settings: Settings,
) -> None:
    with pytest.raises(RuntimeError, match="boom") as raised:
        async with run_booted_app(settings=scenario_settings) as app:
            channel = app.bot.get_partial_messageable(CHANNEL_ID)
            await refused(channel.send(TOO_LONG))
            raise RuntimeError("boom")
    [note] = raised.value.__notes__
    assert "Must be 2000 or fewer in length" in note


async def test_expected_problem_does_not(scenario_settings: Settings) -> None:
    async with run_booted_app(settings=scenario_settings) as app:
        channel = app.bot.get_partial_messageable(CHANNEL_ID)
        with app.server.expecting_problem(match="2000 or fewer"):
            await refused(channel.send(TOO_LONG))
        assert len(app.server.problems) == 1


async def test_expected_problem_that_never_comes_is_an_error(
    lone_server: FakeDiscordServer,
) -> None:
    with (
        pytest.raises(ScenarioHarnessError, match="no problem matched 'nope'"),
        lone_server.expecting_problem(match="nope"),
    ):
        pass


async def test_unknown_route_with_an_empty_body(
    lone_server: FakeDiscordServer,
) -> None:
    async with (
        aiohttp.ClientSession() as client,
        client.post(
            f"{lone_server.base_url}/scenario/empty",
            data=b"",
            headers={"content-type": "application/json"},
        ) as response,
    ):
        assert response.status == 404
    [recorded] = lone_server.requests
    assert (recorded.method, recorded.path) == ("POST", "/api/v10/scenario/empty")
    assert recorded.body is None
    assert lone_server.unexpected_problems == [
        "unknown Discord route: POST /api/v10/scenario/empty"
    ]
