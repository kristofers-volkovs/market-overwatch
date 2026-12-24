"""The look-alike page and the owner at it, on throwaway commands."""

import io
import json
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path

import discord
import pytest
from aiohttp import web
from discord import app_commands
from discord.ext import commands
from playwright.async_api import Browser, Page, expect
from playwright.async_api import Error as PlaywrightError
from pytest_mock import MockerFixture

from scenarios.harness.app import ScenarioApp, run_scenario_app
from scenarios.harness.browser import launch_browser, open_local_page
from scenarios.harness.discord.owner import (
    OPTIONAL_OPTION_PICKED_AGAIN,
    SAME_OPTION_PICKED,
    PageSession,
    ShownButton,
    ShownMessage,
)
from scenarios.harness.errors import ScenarioHarnessError
from scenarios.harness.ids import CHANNEL_ID, GUILD_ID
from scenarios.harness.redraw import require_edited_in_place
from scenarios.harness.sslv_pages import read_fixture
from src.app import StatusService
from src.configs import Settings

PROMPT_CONTENT = "Pick something"
MARKUP = "<b>x</b> <script>document.title='run'</script>"
TOO_LONG = "x" * 2001
AT_ONCE_SECONDS = 1.0
# Long enough for the bot to defer, short enough to wait out.
SHORT_DEADLINE_SECONDS = 0.5
TIMESTAMP = 1766583660  # 2025-12-24 15:41 in Riga
FLATS_URL = "https://www.ss.lv/lv/real-estate/flats/riga/centre/sell/"

type BotInteraction = discord.Interaction[discord.Client]
type Act = Callable[[BotInteraction], Awaitable[None]]


class EchoModal(discord.ui.Modal, title="Echo"):
    first: discord.ui.TextInput[discord.ui.Modal] = discord.ui.TextInput(label="First")
    second: discord.ui.TextInput[discord.ui.Modal] = discord.ui.TextInput(
        label="Second"
    )

    async def on_submit(self, interaction: BotInteraction, /) -> None:
        await interaction.response.edit_message(
            content=f"typed {self.first.value} and {self.second.value}"
        )


class SilentModal(discord.ui.Modal, title="Silent"):
    word: discord.ui.TextInput[discord.ui.Modal] = discord.ui.TextInput(label="Word")

    async def on_submit(self, _interaction: BotInteraction, /) -> None:
        """Never answers."""


class SecondView(discord.ui.View):
    @discord.ui.button(label="Again")
    async def again(
        self, interaction: BotInteraction, _button: discord.ui.Button[discord.ui.View]
    ) -> None:
        await interaction.response.edit_message(content="second view clicked")


class ComponentsView(discord.ui.View):
    """One select and buttons; each answers naming what it received."""

    @discord.ui.select(
        placeholder="Pick a letter",
        options=[
            discord.SelectOption(label="Alpha", value="a"),
            discord.SelectOption(label="Beta", value="b"),
            discord.SelectOption(label="Form", value="form"),
            discord.SelectOption(label="Silent form", value="silent form"),
            discord.SelectOption(label="Only acknowledged", value="quiet"),
            discord.SelectOption(label="New select", value="new"),
        ],
    )
    async def letter(
        self, interaction: BotInteraction, select: discord.ui.Select[discord.ui.View]
    ) -> None:
        match select.values[0]:
            case "form":
                await interaction.response.send_modal(EchoModal())
            case "silent form":
                await interaction.response.send_modal(SilentModal())
            case "quiet":
                await interaction.response.defer()
            case "new":
                # A new view, so its select has a new custom_id.
                await interaction.response.edit_message(view=ComponentsView())
            case letter:
                await interaction.response.edit_message(content=f"chose {letter}")

    @discord.ui.button(label="Press", style=discord.ButtonStyle.primary)
    async def press(
        self, interaction: BotInteraction, _button: discord.ui.Button[discord.ui.View]
    ) -> None:
        await interaction.response.edit_message(content="clicked")

    @discord.ui.button(label="Open form")
    async def open_form(
        self, interaction: BotInteraction, _button: discord.ui.Button[discord.ui.View]
    ) -> None:
        await interaction.response.send_modal(EchoModal())

    @discord.ui.button(label="Refuse", style=discord.ButtonStyle.danger)
    async def refuse(
        self, interaction: BotInteraction, _button: discord.ui.Button[discord.ui.View]
    ) -> None:
        await interaction.response.send_message("refused", ephemeral=True)

    @discord.ui.button(label="Swap")
    async def swap(
        self, interaction: BotInteraction, _button: discord.ui.Button[discord.ui.View]
    ) -> None:
        await interaction.response.edit_message(view=SecondView())

    @discord.ui.button(label="Off", disabled=True)
    async def off(
        self, _interaction: BotInteraction, _button: discord.ui.Button[discord.ui.View]
    ) -> None:
        raise AssertionError("a disabled button was pressed")

    @discord.ui.button(label="Silent", row=2)
    async def silent(
        self, _interaction: BotInteraction, _button: discord.ui.Button[discord.ui.View]
    ) -> None:
        """Never answers."""


class OptionalSelect(discord.ui.Select[discord.ui.View]):
    """May be left empty; a pick is kept in `picks` and only acknowledged."""

    def __init__(self) -> None:
        super().__init__(
            placeholder="Maybe a letter",
            options=[discord.SelectOption(label=label) for label in ("Alpha", "Beta")],
            min_values=0,
        )
        self.picks: list[list[str]] = []

    async def callback(self, interaction: BotInteraction) -> None:
        self.picks.append(self.values)
        await interaction.response.defer()


class ThrowawayCog(commands.Cog):
    echo = app_commands.Group(name="echo", description="Throwaway: subcommands.")

    @app_commands.command(name="components", description="Throwaway: a view.")
    async def components(self, interaction: BotInteraction) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        await interaction.edit_original_response(
            content=PROMPT_CONTENT, view=ComponentsView()
        )

    @app_commands.command(name="silent", description="Throwaway: never answers.")
    async def silent(self, _interaction: BotInteraction) -> None:
        pass

    @app_commands.command(name="count", description="Throwaway: a number.")
    async def count(
        self, interaction: BotInteraction, number: app_commands.Range[int, 1, 20]
    ) -> None:
        await interaction.response.send_message(f"counted {number}")

    @echo.command(name="say", description="Throwaway: repeat the text.")
    async def say(self, interaction: BotInteraction, text: str) -> None:
        await interaction.response.send_message(
            f"said {text}", view=SecondView(), ephemeral=True
        )

    @echo.command(name="quiet", description="Throwaway: say nothing much.")
    async def quiet(self, interaction: BotInteraction) -> None:
        await interaction.response.send_message("shh", ephemeral=True)


class ActCog(commands.Cog):
    """A throwaway /act command that does what the test tells it to."""

    def __init__(self, *, act: Act) -> None:
        self.__act = act

    @app_commands.command(name="act", description="Throwaway.")
    async def act(self, interaction: BotInteraction) -> None:
        await self.__act(interaction)


async def sync_cog(*, app: ScenarioApp, cog: commands.Cog) -> None:
    await app.bot.add_cog(cog)
    guild = discord.Object(id=GUILD_ID)
    app.bot.tree.copy_global_to(guild=guild)
    await app.bot.tree.sync(guild=guild)


async def run_act(*, app: ScenarioApp, act: Act) -> ShownMessage:
    """Sync an /act command that does this, and type it."""
    await sync_cog(app=app, cog=ActCog(act=act))
    return await app.discord.command("act")


async def send_text(*, app: ScenarioApp, text: str, suppress_embeds: bool) -> str:
    """The text as the page shows it."""
    await app.bot.get_partial_messageable(CHANNEL_ID).send(
        text, suppress_embeds=suppress_embeds
    )
    message = await app.discord.next_channel_message()
    return await message.text()


def file_names(directory: Path) -> list[str]:
    return sorted(path.name for path in directory.iterdir())


def open_page(browser: Browser) -> Page:
    """The page the scenario's owner has open."""
    [context] = browser.contexts
    [page] = context.pages
    return page


@pytest.fixture
def artifacts_directory(tmp_path: Path) -> Path:
    """Apart from the scenarios' own: these are not the messages of the bot."""
    return tmp_path


@pytest.fixture
async def components_app(app: ScenarioApp) -> AsyncIterator[ScenarioApp]:
    """The scenario app with the throwaway commands synced."""
    await sync_cog(app=app, cog=ThrowawayCog())
    yield app


@pytest.fixture
async def impatient_app(
    scenario_settings: Settings, browser: Browser, artifacts_directory: Path
) -> AsyncIterator[ScenarioApp]:
    """The same with a short deadline for replies."""
    async with run_scenario_app(
        settings=scenario_settings,
        browser=browser,
        artifacts_directory=artifacts_directory,
        acknowledge_seconds=SHORT_DEADLINE_SECONDS,
    ) as app:
        await sync_cog(app=app, cog=ThrowawayCog())
        yield app


async def test_commands_of_the_bot(app: ScenarioApp) -> None:
    """
    1. The menu lists the synced commands, narrowed by what is typed.
    2. The reply to a command is the returned message.
    3. An unknown option is refused, listing the command's own; the command left
       half typed is not in the way of the next one.
    """
    menu = await app.discord.command_menu(typed="/")
    assert list(menu) == ["/ping", "/scrape", "/overwatch add", "/overwatch list"]
    assert menu["/ping"] == "Check the bot, database and migration state."
    assert list(await app.discord.command_menu(typed="/over")) == [
        "/overwatch add",
        "/overwatch list",
    ]

    pong = await app.discord.command("ping")
    assert pong.ephemeral
    assert pong.content.startswith("Pong!")
    assert await pong.text() == pong.content

    with pytest.raises(
        ScenarioHarnessError, match=r"'nope' in /scrape's.*url, search, pages"
    ):
        await app.discord.command("scrape", nope="x")
    assert (await app.discord.command("ping")).ephemeral


async def test_typing_a_command(components_app: ScenarioApp) -> None:
    """
    1. An unknown command or subcommand is refused, listing the synced ones.
    2. A subcommand runs, with its option.
    3. A number is held to its range.
    4. A missing required option is not sent.
    5. An edit Discord refused, as expected, is made up for by a second one.
    """
    owner = components_app.discord
    with pytest.raises(ScenarioHarnessError, match=r"'/nope'.*/ping, /scrape"):
        await owner.command("nope")
    with pytest.raises(
        ScenarioHarnessError, match=r"'/echo shout'.*/echo say, /echo quiet"
    ):
        await owner.command("echo shout")

    quiet = await owner.command("echo quiet")
    assert await quiet.text() == "shh"
    assert not await quiet.has_components()
    said = await owner.command("echo say", text="hi")
    assert await said.text() == "said hi"
    assert await said.has_components()
    clicked = await said.click(label="Again")
    assert await clicked.text() == "second view clicked"

    counted = await owner.command("count", number=20)
    assert await counted.text() == "counted 20"
    for wrong in (21, "many"):
        with pytest.raises(ScenarioHarnessError, match=r"number: .* from 1 to 20"):
            await owner.command("count", number=wrong)

    with pytest.raises(ScenarioHarnessError, match=r"text: .* needs a value"):
        await owner.command("echo say")

    async def recover(interaction: BotInteraction) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        with pytest.raises(discord.HTTPException):
            await interaction.edit_original_response(content=TOO_LONG)
        await interaction.edit_original_response(content="shorter")

    with components_app.server.expecting_problem(match="2000 or fewer"):
        reply = await run_act(app=components_app, act=recover)
    assert await reply.text() == "shorter"


async def test_missed_deadlines(
    impatient_app: ScenarioApp, mocker: MockerFixture
) -> None:
    """
    What the owner is told when the bot does not answer in time.

    1. A command.
    2. A command that raised: its error too.
    3. A button.
    4. A modal whose submit raised: its error too. It stays open.
    """
    owner = impatient_app.discord
    server = impatient_app.server
    with (
        server.expecting_problem(match="/silent was not answered"),
        pytest.raises(
            ScenarioHarnessError, match="/silent: The application did not respond"
        ),
    ):
        await owner.command("silent")

    mocker.patch.object(StatusService, "get_status", side_effect=RuntimeError("boom"))
    with (
        server.expecting_problem(match="/ping was not answered"),
        pytest.raises(
            ScenarioHarnessError,
            match=r"(?s)application did not respond.*RuntimeError: boom",
        ),
    ):
        await owner.command("ping")

    prompt = await owner.command("components")
    with (
        server.expecting_problem(match="was not answered"),
        pytest.raises(ScenarioHarnessError, match="'Silent': This interaction failed"),
    ):
        await prompt.click(label="Silent")

    await prompt.choose(placeholder="Pick a letter", option="Silent form")
    mocker.patch.object(SilentModal, "on_submit", side_effect=RuntimeError("boom"))
    with (
        server.expecting_problem(match="callback of SilentModal"),
        server.expecting_problem(match="was not answered"),
        pytest.raises(
            ScenarioHarnessError,
            match=r"(?s)'Silent': Something went wrong. Try again"
            r".*callback of SilentModal: RuntimeError: boom",
        ),
    ):
        await owner.submit_modal(values={"Word": "x"})
    assert await owner.modal_title() == "Silent"


async def test_refused_edit_is_named(
    scenario_settings: Settings, browser: Browser, artifacts_directory: Path
) -> None:
    async def defer_and_edit(interaction: BotInteraction) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        await interaction.edit_original_response(content=TOO_LONG)

    with pytest.raises(ScenarioHarnessError, match="unexpected Discord problems"):
        async with run_scenario_app(
            settings=scenario_settings,
            browser=browser,
            artifacts_directory=artifacts_directory,
        ) as app:
            await sync_cog(app=app, cog=ActCog(act=defer_and_edit))
            started = time.monotonic()
            with pytest.raises(
                ScenarioHarnessError,
                match=r"/act\n.*'content'.*Must be 2000 or fewer in length\.",
            ):
                await app.discord.command("act")
            assert time.monotonic() - started < AT_ONCE_SECONDS


async def test_page_learns_of_a_message_once_the_bot_does(
    app: ScenarioApp, monkeypatch: pytest.MonkeyPatch
) -> None:
    while_answering: list[tuple[int, int]] = []
    write_eof = web.Response.write_eof

    async def count_and_write(response: web.Response, data: bytes = b"") -> None:
        while_answering.append(
            (len(app.server.messages), len(app.server.page.messages))
        )
        await write_eof(response, data)

    monkeypatch.setattr(web.Response, "write_eof", count_and_write)
    await app.bot.get_partial_messageable(CHANNEL_ID).send("hello")
    message = await app.discord.next_channel_message()
    # The server's own second call finds the answer already written.
    assert while_answering[0] == (1, 0)
    assert await message.text() == "hello"


async def test_text(app: ScenarioApp, browser: Browser) -> None:
    """
    1. Markup is shown as typed, and does nothing.
    2. Only a bare link would get a preview, unless embeds are suppressed.
    3. Markdown is drawn, timestamps in the reader's zone.
    4. Markup in a button, a select and its option is shown as typed too.
    """
    page = open_page(browser)
    title = await page.title()
    assert "look-alike" in title
    shown = await send_text(app=app, text=MARKUP, suppress_embeds=False)
    assert shown == MARKUP
    assert await page.title() == title
    assert await page.locator("#log b, #log script").count() == 0

    link = "https://a.lv/"
    for text, suppress_embeds, expected in (
        (f"<{link}>", False, link),
        (link, False, f"{link}\nLink preview: {link}"),
        (link, True, link),
    ):
        assert expected == await send_text(
            app=app, text=text, suppress_embeds=suppress_embeds
        )

    shown = await send_text(
        app=app,
        text=f"**bold *both*** *it* __under__ ~~gone~~ `**code**` <t:{TIMESTAMP}:f>\n"
        "  2 * 3 * 4, snake_case_name, 5 < 6",
        suppress_embeds=False,
    )
    assert shown == (
        "bold both it under gone **code** December 24, 2025 at 3:41 PM\n"
        "  2 * 3 * 4, snake_case_name, 5 < 6"
    )
    for tag, texts in {
        "strong": ["bold both"],
        "em": ["both", "it"],
        "u": ["under"],
        "s": ["gone"],
        "code": ["**code**"],
    }.items():
        drawn = page.locator(".content").last.locator(tag)
        assert await drawn.all_inner_texts() == texts

    async def reply(interaction: BotInteraction) -> None:
        view = discord.ui.View()
        view.add_item(discord.ui.Button(label=MARKUP))
        view.add_item(
            discord.ui.Select(
                placeholder=MARKUP,
                options=[discord.SelectOption(label=MARKUP, description=MARKUP)],
            )
        )
        await interaction.response.send_message(f"**{MARKUP}**", view=view)

    message = await run_act(app=app, act=reply)
    assert await message.text() == MARKUP
    assert await message.buttons() == [ShownButton(label=MARKUP, disabled=False)]
    assert await message.options(placeholder=MARKUP) == [MARKUP]
    assert await page.title() == title


async def test_buttons(components_app: ScenarioApp) -> None:
    """
    1. A deferred reply becomes the prompt with its buttons and select.
    2. A disabled button, and a button, select or option that is not there, fail at
       once, listing what is.
    3. A click answered with a new message returns that one.
    4. A click answered with an edit changes the message in place.
    5. The buttons of a view that replaced the first one can be clicked.
    """
    prompt = await components_app.discord.command("components")
    assert prompt.ephemeral
    assert await prompt.text() == PROMPT_CONTENT
    assert [button.label for button in await prompt.buttons()] == [
        "Press",
        "Open form",
        "Refuse",
        "Swap",
        "Off",
        "Silent",
    ]
    assert (await prompt.options(placeholder="Pick a letter"))[:2] == ["Alpha", "Beta"]

    started = time.monotonic()
    with pytest.raises(
        ScenarioHarnessError, match=r"'Off' is disabled.*Press, .*Off \(disabled\)"
    ):
        await prompt.click(label="Off")
    assert time.monotonic() - started < AT_ONCE_SECONDS
    started = time.monotonic()
    with pytest.raises(ScenarioHarnessError, match=r"'Nope'.*Press, Open form"):
        await prompt.click(label="Nope")
    with pytest.raises(ScenarioHarnessError, match=r"'Nope'.*Pick a letter"):
        await prompt.choose(placeholder="Nope", option="Alpha")
    with pytest.raises(ScenarioHarnessError, match=r"'Gamma'.*Alpha, Beta"):
        await prompt.choose(placeholder="Pick a letter", option="Gamma")
    assert time.monotonic() - started < AT_ONCE_SECONDS

    refused = await prompt.click(label="Refuse")
    assert (await refused.text(), refused.ephemeral) == ("refused", True)
    with pytest.raises(
        ScenarioHarnessError, match="sent another message, 'refused', instead"
    ):
        require_edited_in_place(message=prompt, answer=refused)
    assert await prompt.text() == PROMPT_CONTENT

    clicked = await prompt.click(label="Press")
    require_edited_in_place(message=prompt, answer=clicked)
    assert await clicked.text() == "clicked"
    assert await prompt.text() == "clicked"

    swapped = await prompt.click(label="Swap")
    assert await swapped.buttons() == [ShownButton(label="Again", disabled=False)]
    again = await swapped.click(label="Again")
    assert await again.text() == "second view clicked"


async def test_selects(components_app: ScenarioApp) -> None:
    """
    1. A pick that is only acknowledged changes nothing.
    2. A select with a new custom_id starts empty: the same option can be picked.
    3. A pick sends the option's value.
    4. An optional select sends each pick; picking the shown one again is refused.
    5. The two optional selects of /scrape's range picker, on the saved flats page.
    """
    owner = components_app.discord
    prompt = await owner.command("components")
    same = await prompt.choose(placeholder="Pick a letter", option="Only acknowledged")
    assert await same.text() == PROMPT_CONTENT

    for _ in range(2):
        redrawn = await prompt.choose(placeholder="Pick a letter", option="New select")
        assert await redrawn.text() == PROMPT_CONTENT

    for option, text in (("Alpha", "chose a"), ("Beta", "chose b")):
        chosen = await prompt.choose(placeholder="Pick a letter", option=option)
        assert await chosen.text() == text

    select = OptionalSelect()

    async def reply(interaction: BotInteraction) -> None:
        view = discord.ui.View()
        view.add_item(select)
        await interaction.response.send_message(PROMPT_CONTENT, view=view)

    prompt = await run_act(app=components_app, act=reply)
    for option in ("Alpha", "Beta"):
        same = await prompt.choose(placeholder="Maybe a letter", option=option)
        assert await same.text() == PROMPT_CONTENT
    with pytest.raises(ScenarioHarnessError, match=OPTIONAL_OPTION_PICKED_AGAIN):
        await prompt.choose(placeholder="Maybe a letter", option="Beta")
    assert select.picks == [["Alpha"], ["Beta"]]

    components_app.sslv.serve(url=FLATS_URL, html=read_fixture("flats_list.html"))
    prompt = await owner.command("scrape", url=FLATS_URL)
    await prompt.choose(placeholder="Add filter", option="Istabas")
    await prompt.choose(placeholder="Istabas: minimum", option="2")
    await prompt.choose(placeholder="Istabas: maximum", option="4")
    ranged = await prompt.click(label="Set")
    assert (await ranged.text()).endswith("\n  Istabas: 2 to 4")


async def test_modals(components_app: ScenarioApp) -> None:
    """
    1. With no modal open there is nothing to submit.
    2. A button opens one; its answer edits the message.
    3. A select opens one; picking that option again sends nothing. Assumed:
       agent_docs/discord_client.md.
    4. What is typed is checked before it is sent, and an open modal covers the page.
    """
    owner = components_app.discord
    prompt = await owner.command("components")
    with pytest.raises(ScenarioHarnessError, match="no modal is open"):
        await owner.submit_modal(values={})

    typed = {"First": "one", "Second": "two"}
    opened = await prompt.click(label="Open form")
    assert await opened.text() == PROMPT_CONTENT
    assert await owner.modal_title() == "Echo"
    answered = await owner.submit_modal(values=typed)
    assert await answered.text() == "typed one and two"
    assert await owner.modal_title() is None

    await prompt.choose(placeholder="Pick a letter", option="Form")
    await owner.submit_modal(values=typed)
    with pytest.raises(ScenarioHarnessError, match=SAME_OPTION_PICKED):
        await prompt.choose(placeholder="Pick a letter", option="Form")
    assert await owner.modal_title() is None

    await prompt.click(label="Open form")
    with pytest.raises(ScenarioHarnessError, match=r"'Third'.*First, Second"):
        await owner.submit_modal(values={"Third": "x"})
    with pytest.raises(ScenarioHarnessError, match=r"Second: .* is required"):
        await owner.submit_modal(values={"First": "one"})
    with pytest.raises(ScenarioHarnessError, match="'Echo' is open"):
        await prompt.click(label="Press")


async def test_acting_after_a_failed_action(components_app: ScenarioApp) -> None:
    """What a failed action, or a look at the menu, left open is not in the way."""
    owner = components_app.discord
    prompt = await owner.command("components")

    async def absent_option() -> None:
        with pytest.raises(ScenarioHarnessError, match="'Gamma'"):
            await prompt.choose(placeholder="Pick a letter", option="Gamma")

    async def unknown_command() -> None:
        with pytest.raises(ScenarioHarnessError, match="'/nope'"):
            await owner.command("nope")

    async def unknown_command_option() -> None:
        with pytest.raises(ScenarioHarnessError, match="'nope' in /scrape's"):
            await owner.command("scrape", nope="x")

    async def refused_option_value() -> None:
        with pytest.raises(ScenarioHarnessError, match="from 1 to 20"):
            await owner.command("count", number=21)

    async def command_menu() -> None:
        await owner.command_menu(typed="/")

    async def click() -> None:
        await prompt.click(label="Press")

    async def options() -> None:
        offered = await prompt.options(placeholder="Pick a letter")
        assert offered[:2] == ["Alpha", "Beta"]

    async def choose() -> None:
        # Its answer brings a new select, so it can be picked each time.
        await prompt.choose(placeholder="Pick a letter", option="New select")

    async def command() -> None:
        await owner.command("echo quiet")

    for leave_open in (
        absent_option,
        unknown_command,
        unknown_command_option,
        refused_option_value,
        command_menu,
    ):
        for act in (click, options, choose, command):
            await leave_open()
            try:
                await act()
            except Exception as error:
                error.add_note(f"{act.__name__} after {leave_open.__name__}")
                raise


async def test_messages_besides_the_reply(app: ScenarioApp, browser: Browser) -> None:
    """
    1. Waiting for a channel message ends when none is posted.
    2. A channel message with a file.
    3. Channel messages are returned in order, once each.
    4. Follow-ups after a reply, each as private as it was sent.
    5. Waiting for a follow-up ends when there is only a reply.
    """
    with pytest.raises(
        ScenarioHarnessError, match=r"channel message: none .* within 0\.05 seconds"
    ):
        await app.discord.next_channel_message(timeout_seconds=0.05)

    channel = app.bot.get_partial_messageable(CHANNEL_ID)
    await channel.send(
        "hello", file=discord.File(io.BytesIO(b"a,b\n"), filename="x.csv")
    )
    message = await app.discord.next_channel_message()
    assert message.content == "hello"
    assert message.files == {"x.csv": b"a,b\n"}
    assert not message.ephemeral
    assert await message.text() == "hello\nx.csv\n4 bytes"

    await channel.send("first")
    await channel.send("second")
    for text in ("first", "second"):
        assert await (await app.discord.next_channel_message()).text() == text

    async def reply_and_follow_up(interaction: BotInteraction) -> None:
        await interaction.response.send_message("reply")
        await interaction.followup.send("only for you", ephemeral=True)
        await interaction.followup.send("for all")

    async def shown(message: ShownMessage) -> tuple[str, bool]:
        return await message.text(), message.ephemeral

    reply = await run_act(app=app, act=reply_and_follow_up)
    private = await app.discord.next_follow_up()
    public = await app.discord.next_follow_up()
    assert await shown(reply) == ("reply", False)
    assert await shown(private) == ("only for you", True)
    assert await shown(public) == ("for all", False)
    marked = open_page(browser).locator("article", has_text="Only you can see this")
    assert await marked.locator(".body").all_inner_texts() == ["only for you"]

    await app.discord.command("ping")
    with pytest.raises(
        ScenarioHarnessError, match=r"follow-up: none .* within 0\.05 seconds"
    ):
        await app.discord.next_follow_up(timeout_seconds=0.05)


async def test_broken_page(
    app: ScenarioApp, browser: Browser, artifacts_directory: Path
) -> None:
    """
    1. An error of the browser is told with the problems and command errors so far.
    2. What the page cannot draw is a problem; the step's picture is taken all the same.
    3. When the picture fails as well, both are told.
    """
    page = open_page(browser)
    session = PageSession(
        page=page, server=app.server, command_errors=app.command_errors
    )

    async def act() -> None:
        await page.evaluate("fetch('/nowhere').then(answer => answer.status)")
        app.command_errors.append(RuntimeError("boom"))
        await page.locator("#absent").click(timeout=1)

    async def why_nothing_sent() -> str:
        return "nothing sent"

    with (
        app.server.expecting_problem(match="unknown Discord route"),
        pytest.raises(
            ScenarioHarnessError,
            match=r"(?s)^press: .*Timeout.*GET /nowhere.*RuntimeError: boom",
        ),
    ):
        await session.interact(name="press", act=act, why_nothing_sent=why_nothing_sent)

    async def reply(interaction: BotInteraction) -> None:
        view = discord.ui.View()
        view.add_item(discord.ui.Button(label="Party", emoji="🎉"))
        await interaction.response.send_message("emoji", view=view)

    with (
        app.server.expecting_problem(match=r"emoji .* not supported"),
        pytest.raises(ScenarioHarnessError, match=r"the page broke.*emoji"),
    ):
        async with app.step("1. broken page"):
            await run_act(app=app, act=reply)
    assert "01-broken-page.png" in file_names(artifacts_directory)

    with pytest.raises(ScenarioHarnessError, match=r"the page broke.*emoji") as told:
        # A directory is no picture's path.
        await app.discord.screenshot(path=artifacts_directory)
    [note] = told.value.__notes__
    assert note.startswith("no picture: ")


async def test_failed_scenario_leaves_its_screenshots_and_messages(
    scenario_settings: Settings, browser: Browser, artifacts_directory: Path
) -> None:
    with pytest.raises(RuntimeError, match="boom"):
        async with run_scenario_app(
            settings=scenario_settings,
            browser=browser,
            artifacts_directory=artifacts_directory,
        ) as app:
            channel = app.bot.get_partial_messageable(CHANNEL_ID)
            page = open_page(browser)
            async with app.step("1. more messages than fit"):
                await channel.send("\n".join(["first"] * 50))
                await app.discord.next_channel_message()
                # As after a click on an old message.
                await page.locator("#log").evaluate("log => { log.scrollTop = 0; }")
                await channel.send("newest")
                newest = page.locator("article", has_text="newest")
                await app.discord.next_channel_message()
                await expect(newest).not_to_be_in_viewport()
            await expect(newest).to_be_in_viewport(ratio=1)
            async with app.step("2. fails"):
                raise RuntimeError("boom")
    assert file_names(artifacts_directory) == [
        "01-more-messages-than-fit.png",
        "02-fails.png",
        "messages.json",
    ]
    messages = json.loads((artifacts_directory / "messages.json").read_text())
    assert [set(message) for message in messages] == [{"payload", "answer"}] * 2
    assert messages[1]["payload"]["content"] == "newest"
    assert messages[1]["answer"]["content"] == "newest"


async def test_missing_page_request_is_blocked(browser: Browser) -> None:
    async with open_local_page(browser=browser) as page:
        with pytest.raises(PlaywrightError, match="ERR_BLOCKED_BY_CLIENT"):
            await page.goto("https://example.com/")


async def test_missing_browser_names_the_command(
    monkeypatch: pytest.MonkeyPatch, tmp_path_factory: pytest.TempPathFactory
) -> None:
    monkeypatch.setenv(
        "PLAYWRIGHT_BROWSERS_PATH", str(tmp_path_factory.mktemp("browsers"))
    )
    with pytest.raises(pytest.fail.Exception, match="Run `make browser`"):
        async with launch_browser():
            pass
