"""The look-alike page and the owner at it, on throwaway commands."""

import io
import json
import time
from collections.abc import AsyncIterator
from functools import partial
from pathlib import Path

import discord
import pytest
from discord import app_commands
from discord.ext import commands
from playwright.async_api import Browser, Page, expect
from playwright.async_api import Error as PlaywrightError
from pytest_mock import MockerFixture

from scenarios.harness.app import ScenarioApp, run_scenario_app
from scenarios.harness.browser import launch_browser, open_local_page
from scenarios.harness.discord.owner import (
    OPTIONAL_SELECT_PICKED_AGAIN,
    SAME_OPTION_PICKED,
    PageSession,
    ShownButton,
    ShownMessage,
)
from scenarios.harness.errors import ScenarioHarnessError
from scenarios.harness.ids import CHANNEL_ID
from scenarios.harness.redraw import require_edited_in_place
from scenarios.harness.steps import named_step
from scenarios.harness.throwaway_commands import (
    Act,
    ActCog,
    BotInteraction,
    sync_cog,
)
from src.app import StatusService
from src.configs import Settings
from src.discord_bot.callback_button import CallbackButton

PROMPT_CONTENT = "Pick something"
MARKUP = "<b>x</b> <script>document.title='run'</script>"
TOO_LONG = "x" * 2001
AT_ONCE_SECONDS = 1.0
# Long enough for the bot to defer, short enough to wait out.
SHORT_DEADLINE_SECONDS = 0.5
TIMESTAMP = 1766583660  # 2025-12-24 15:41 in Riga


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
            discord.SelectOption(label="Open a modal", value="modal"),
            discord.SelectOption(label="Open a silent modal", value="silent modal"),
            discord.SelectOption(label="Only acknowledge", value="acknowledge"),
            discord.SelectOption(label="Draw a new select", value="new select"),
        ],
    )
    async def letter(
        self, interaction: BotInteraction, select: discord.ui.Select[discord.ui.View]
    ) -> None:
        match select.values[0]:
            case "modal":
                await interaction.response.send_modal(EchoModal())
            case "silent modal":
                await interaction.response.send_modal(SilentModal())
            case "acknowledge":
                await interaction.response.defer()
            case "new select":
                # A new view, so its select has a new custom_id.
                await interaction.response.edit_message(view=ComponentsView())
            case letter:
                await interaction.response.edit_message(content=f"chose {letter}")

    @discord.ui.button(label="Edit", style=discord.ButtonStyle.primary)
    async def edit(
        self, interaction: BotInteraction, _button: discord.ui.Button[discord.ui.View]
    ) -> None:
        await interaction.response.edit_message(content="edited")

    @discord.ui.button(label="Open a modal")
    async def open_modal(
        self, interaction: BotInteraction, _button: discord.ui.Button[discord.ui.View]
    ) -> None:
        await interaction.response.send_modal(EchoModal())

    @discord.ui.button(label="Send another", style=discord.ButtonStyle.danger)
    async def send_another(
        self, interaction: BotInteraction, _button: discord.ui.Button[discord.ui.View]
    ) -> None:
        await interaction.response.send_message("another", ephemeral=True)

    @discord.ui.button(label="Replace the view")
    async def replace_view(
        self, interaction: BotInteraction, _button: discord.ui.Button[discord.ui.View]
    ) -> None:
        await interaction.response.edit_message(view=SecondView())

    @discord.ui.button(label="Off", disabled=True)
    async def off(
        self, _interaction: BotInteraction, _button: discord.ui.Button[discord.ui.View]
    ) -> None:
        raise AssertionError("a disabled button was pressed")

    @discord.ui.button(label="Never answer", row=2)
    async def never_answer(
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


async def run_act(*, app: ScenarioApp, act: Act) -> ShownMessage:
    """Sync an /act command that does this, and type it."""
    await sync_cog(bot=app.bot, cog=ActCog(act=act))
    return await app.owner.command("act")


async def send_text(*, app: ScenarioApp, text: str, suppress_embeds: bool) -> str:
    """The text as the page shows it."""
    await app.bot.get_partial_messageable(CHANNEL_ID).send(
        text, suppress_embeds=suppress_embeds
    )
    message = await app.owner.next_channel_message()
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
async def components_app(app: ScenarioApp) -> ScenarioApp:
    """The scenario app with the throwaway commands synced."""
    await sync_cog(bot=app.bot, cog=ThrowawayCog())
    return app


@pytest.fixture
async def impatient_app(
    scenario_settings: Settings, browser: Browser, artifacts_directory: Path
) -> AsyncIterator[ScenarioApp]:
    """The same with a short deadline for replies."""
    async with run_scenario_app(
        settings=scenario_settings,
        browser=browser,
        artifacts_directory=artifacts_directory,
        reply_deadline_seconds=SHORT_DEADLINE_SECONDS,
    ) as app:
        await sync_cog(bot=app.bot, cog=ThrowawayCog())
        yield app


async def test_commands_of_the_bot(app: ScenarioApp) -> None:
    """The bot's own commands, in the menu and typed."""
    owner = app.owner
    with named_step("1. the menu lists the synced commands, narrowed by the text"):
        menu = await owner.command_menu(typed="/")
        assert list(menu) == [
            "/ping",
            "/scrape",
            "/overwatch add",
            "/overwatch list",
            "/workers running",
            "/workers history",
            "/settings",
        ]
        assert menu["/ping"] == "Check the bot, database and migration state."
        narrowed = await owner.command_menu(typed="/over")
        assert list(narrowed) == ["/overwatch add", "/overwatch list"]

    with named_step("2. the reply to a command is the returned message"):
        pong = await owner.command("ping")
        assert pong.ephemeral
        assert pong.content.startswith("Pong!")
        assert await pong.text() == pong.content

    with named_step("3. an unknown option is refused, listing the command's own"):
        with pytest.raises(
            ScenarioHarnessError, match=r"'nope' in /scrape's.*url, search, pages"
        ):
            await owner.command("scrape", nope="x")
        # The command left half typed is not in the way.
        assert (await owner.command("ping")).ephemeral


async def test_typing_a_command(components_app: ScenarioApp) -> None:
    """Names, options and their values; what cannot be sent is refused."""
    app = components_app
    owner = app.owner
    with named_step("1. an unknown command is refused, listing the synced ones"):
        with pytest.raises(ScenarioHarnessError, match=r"'/nope'.*/ping, /scrape"):
            await owner.command("nope")
        with pytest.raises(
            ScenarioHarnessError, match=r"'/echo shout'.*/echo say, /echo quiet"
        ):
            await owner.command("echo shout")

    with named_step("2. a subcommand runs, with its option"):
        quiet = await owner.command("echo quiet")
        assert await quiet.text() == "shh"
        assert not await quiet.has_components()
        said = await owner.command("echo say", text="hi")
        assert await said.text() == "said hi"
        assert await said.has_components()
        clicked = await said.click(label="Again")
        assert await clicked.text() == "second view clicked"

    with named_step("3. a number is held to its range"):
        counted = await owner.command("count", number=20)
        assert await counted.text() == "counted 20"
        for wrong in (21, "many"):
            with pytest.raises(ScenarioHarnessError, match=r"number: .* from 1 to 20"):
                await owner.command("count", number=wrong)

    with (
        named_step("4. a missing required option is not sent"),
        pytest.raises(ScenarioHarnessError, match=r"text: .* needs a value"),
    ):
        await owner.command("echo say")

    async def edit_again(interaction: BotInteraction) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        with pytest.raises(discord.HTTPException):
            await interaction.edit_original_response(content=TOO_LONG)
        await interaction.edit_original_response(content="shorter")

    with named_step("5. an edit after an expected refusal is waited for"):
        with app.server.expecting_problem(match="2000 or fewer"):
            reply = await run_act(app=app, act=edit_again)
        assert await reply.text() == "shorter"


async def test_missed_deadlines(
    impatient_app: ScenarioApp, mocker: MockerFixture
) -> None:
    """What the owner is told when the bot does not answer in time."""
    app = impatient_app
    owner = app.owner
    server = app.server
    with (
        named_step("1. a command"),
        server.expecting_problem(match="/silent was not answered"),
        pytest.raises(
            ScenarioHarnessError, match="/silent: The application did not respond"
        ),
    ):
        await owner.command("silent")

    with named_step("2. a command that raised: the bot answers, its error is noted"):
        mocker.patch.object(
            StatusService, "get_status", side_effect=RuntimeError("boom")
        )
        failed = await owner.command("ping")
        assert failed.content == "Something went wrong. See the log."
        assert [str(error) for error in app.command_errors] == ["boom"]

    with named_step("3. a button"):
        prompt = await owner.command("components")
        with (
            server.expecting_problem(match="was not answered"),
            pytest.raises(
                ScenarioHarnessError, match="'Never answer': This interaction failed"
            ),
        ):
            await prompt.click(label="Never answer")

    with named_step("4. a modal whose submit raised: its error too; it stays open"):
        await prompt.choose(placeholder="Pick a letter", option="Open a silent modal")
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
            await sync_cog(bot=app.bot, cog=ActCog(act=defer_and_edit))
            started = time.monotonic()
            with pytest.raises(
                ScenarioHarnessError,
                match=r"/act\n.*'content'.*Must be 2000 or fewer in length\.",
            ):
                await app.owner.command("act")
            assert time.monotonic() - started < AT_ONCE_SECONDS


async def test_text(app: ScenarioApp, browser: Browser) -> None:
    """How the page draws what the bot wrote."""
    page = open_page(browser)
    title = await page.title()
    with named_step("1. markup is shown as typed, and does nothing"):
        assert "look-alike" in title
        shown = await send_text(app=app, text=MARKUP, suppress_embeds=False)
        assert shown == MARKUP
        assert await page.title() == title
        assert await page.locator("#log b, #log script").count() == 0

    with named_step("2. only a bare link gets a preview, unless suppressed"):
        link = "https://a.lv/"
        for text, suppress_embeds, expected in (
            (f"<{link}>", False, link),
            (link, False, f"{link}\nLink preview: {link}"),
            (link, True, link),
        ):
            assert expected == await send_text(
                app=app, text=text, suppress_embeds=suppress_embeds
            )

    with named_step("3. Markdown is drawn, timestamps in the reader's zone"):
        shown = await send_text(
            app=app,
            text="**bold *both*** *it* __under__ ~~gone~~ `**code**`"
            f" <t:{TIMESTAMP}:f>\n"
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

    async def reply_with_markup(interaction: BotInteraction) -> None:
        view = discord.ui.View()
        view.add_item(discord.ui.Button(label=MARKUP))
        view.add_item(
            discord.ui.Select(
                placeholder=MARKUP,
                options=[discord.SelectOption(label=MARKUP, description=MARKUP)],
            )
        )
        await interaction.response.send_message(f"**{MARKUP}**", view=view)

    with named_step("4. markup in a button and a select is shown as typed too"):
        message = await run_act(app=app, act=reply_with_markup)
        assert await message.text() == MARKUP
        assert await message.buttons() == [ShownButton(label=MARKUP, disabled=False)]
        assert await message.options(placeholder=MARKUP) == [MARKUP]
        assert await page.title() == title


async def test_buttons(components_app: ScenarioApp) -> None:
    """What a click returns, and what cannot be clicked."""
    app = components_app
    with named_step("1. a deferred reply becomes the prompt with its components"):
        prompt = await app.owner.command("components")
        assert prompt.ephemeral
        assert await prompt.text() == PROMPT_CONTENT
        assert [button.label for button in await prompt.buttons()] == [
            "Edit",
            "Open a modal",
            "Send another",
            "Replace the view",
            "Off",
            "Never answer",
        ]
        options = await prompt.options(placeholder="Pick a letter")
        assert options[:2] == ["Alpha", "Beta"]

    with named_step("2. what is disabled or not there fails at once, naming it"):
        started = time.monotonic()
        with pytest.raises(
            ScenarioHarnessError, match=r"'Off' is disabled.*Edit, .*Off \(disabled\)"
        ):
            await prompt.click(label="Off")
        assert time.monotonic() - started < AT_ONCE_SECONDS
        started = time.monotonic()
        with pytest.raises(ScenarioHarnessError, match=r"'Nope'.*Edit, Open a modal"):
            await prompt.click(label="Nope")
        with pytest.raises(ScenarioHarnessError, match=r"'Nope'.*Pick a letter"):
            await prompt.choose(placeholder="Nope", option="Alpha")
        with pytest.raises(ScenarioHarnessError, match=r"'Gamma'.*Alpha, Beta"):
            await prompt.choose(placeholder="Pick a letter", option="Gamma")
        assert time.monotonic() - started < AT_ONCE_SECONDS

    with named_step("3. a click answered with a new message returns that one"):
        another = await prompt.click(label="Send another")
        assert (await another.text(), another.ephemeral) == ("another", True)
        with pytest.raises(
            ScenarioHarnessError, match="sent another message, 'another', instead"
        ):
            require_edited_in_place(message=prompt, answer=another)
        assert await prompt.text() == PROMPT_CONTENT

    with named_step("4. a click answered with an edit changes the message in place"):
        edited = await prompt.click(label="Edit")
        require_edited_in_place(message=prompt, answer=edited)
        assert await edited.text() == "edited"
        assert await prompt.text() == "edited"

    with named_step("5. the buttons of a view that replaced the first one work"):
        replaced = await prompt.click(label="Replace the view")
        assert await replaced.buttons() == [ShownButton(label="Again", disabled=False)]
        again = await replaced.click(label="Again")
        assert await again.text() == "second view clicked"


async def test_selects(components_app: ScenarioApp) -> None:
    """What a pick sends, and when it sends nothing."""
    app = components_app
    with named_step("1. a pick that is only acknowledged changes nothing"):
        prompt = await app.owner.command("components")
        same = await prompt.choose(
            placeholder="Pick a letter", option="Only acknowledge"
        )
        assert await same.text() == PROMPT_CONTENT

    with named_step("2. a select with a new custom_id starts empty"):
        # So the same option can be picked in it.
        for _ in range(2):
            redrawn = await prompt.choose(
                placeholder="Pick a letter", option="Draw a new select"
            )
            assert await redrawn.text() == PROMPT_CONTENT

    with named_step("3. a pick sends the option's value"):
        for option, text in (("Alpha", "chose a"), ("Beta", "chose b")):
            chosen = await prompt.choose(placeholder="Pick a letter", option=option)
            assert await chosen.text() == text

    select = OptionalSelect()

    async def reply_with_select(interaction: BotInteraction) -> None:
        view = discord.ui.View()
        view.add_item(select)
        await interaction.response.send_message(PROMPT_CONTENT, view=view)

    with named_step("4. an optional select sends each pick, no shown one again"):
        prompt = await run_act(app=app, act=reply_with_select)
        for option in ("Alpha", "Beta"):
            same = await prompt.choose(placeholder="Maybe a letter", option=option)
            assert await same.text() == PROMPT_CONTENT
        with pytest.raises(ScenarioHarnessError, match=OPTIONAL_SELECT_PICKED_AGAIN):
            await prompt.choose(placeholder="Maybe a letter", option="Beta")
        assert select.picks == [["Alpha"], ["Beta"]]


async def test_modals(components_app: ScenarioApp) -> None:
    """Opening a modal, and submitting it."""
    app = components_app
    owner = app.owner
    typed = {"First": "one", "Second": "two"}
    with named_step("1. with no modal open there is nothing to submit"):
        prompt = await owner.command("components")
        with pytest.raises(ScenarioHarnessError, match="no modal is open"):
            await owner.submit_modal(values={})

    with named_step("2. a button opens one, whose answer edits the message"):
        opened = await prompt.click(label="Open a modal")
        assert await opened.text() == PROMPT_CONTENT
        assert await owner.modal_title() == "Echo"
        answered = await owner.submit_modal(values=typed)
        assert await answered.text() == "typed one and two"
        assert await owner.modal_title() is None

    with named_step("3. a select opens one; that option again sends nothing"):
        # Assumed: agent_docs/discord_client.md "Selects".
        await prompt.choose(placeholder="Pick a letter", option="Open a modal")
        await owner.submit_modal(values=typed)
        with pytest.raises(ScenarioHarnessError, match=SAME_OPTION_PICKED):
            await prompt.choose(placeholder="Pick a letter", option="Open a modal")
        assert await owner.modal_title() is None

    with named_step("4. what is typed is checked; an open modal covers the page"):
        await prompt.click(label="Open a modal")
        with pytest.raises(ScenarioHarnessError, match=r"'Third'.*First, Second"):
            await owner.submit_modal(values={"Third": "x"})
        with pytest.raises(ScenarioHarnessError, match=r"Second: .* is required"):
            await owner.submit_modal(values={"First": "one"})
        with pytest.raises(ScenarioHarnessError, match="'Echo' is open"):
            await prompt.click(label="Edit")


async def test_acting_after_a_failed_action(components_app: ScenarioApp) -> None:
    """What a failed action, or a look at the menu, left open is not in the way."""
    owner = components_app.owner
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
        await prompt.click(label="Edit")

    async def options() -> None:
        offered = await prompt.options(placeholder="Pick a letter")
        assert offered[:2] == ["Alpha", "Beta"]

    async def choose() -> None:
        # Its answer brings a new select, so it can be picked each time.
        await prompt.choose(placeholder="Pick a letter", option="Draw a new select")

    async def command() -> None:
        await owner.command("echo quiet")

    for leave_open in (
        absent_option,
        unknown_command,
        unknown_command_option,
        refused_option_value,
        command_menu,
    ):
        for action in (click, options, choose, command):
            await leave_open()
            try:
                await action()
            except Exception as error:
                error.add_note(f"{action.__name__} after {leave_open.__name__}")
                raise


async def test_messages_besides_the_reply(app: ScenarioApp, browser: Browser) -> None:
    """Channel messages and follow-ups, each returned once and in order."""
    channel = app.bot.get_partial_messageable(CHANNEL_ID)
    with (
        named_step("1. waiting for a channel message ends when none is sent"),
        pytest.raises(
            ScenarioHarnessError, match=r"channel message: none .* within 0\.05 seconds"
        ),
    ):
        await app.owner.next_channel_message(timeout_seconds=0.05)

    with named_step("2. a channel message with a file"):
        await channel.send(
            "hello", file=discord.File(io.BytesIO(b"a,b\n"), filename="x.csv")
        )
        message = await app.owner.next_channel_message()
        assert message.content == "hello"
        assert message.files == {"x.csv": b"a,b\n"}
        assert not message.ephemeral
        assert await message.text() == "hello\nx.csv\n4 bytes"

    with named_step("3. channel messages are returned in order, once each"):
        await channel.send("first")
        await channel.send("second")
        for text in ("first", "second"):
            assert await (await app.owner.next_channel_message()).text() == text

    async def reply_and_follow_up(interaction: BotInteraction) -> None:
        await interaction.response.send_message("reply")
        await interaction.followup.send("only for you", ephemeral=True)
        await interaction.followup.send("for all")

    async def shown(message: ShownMessage) -> tuple[str, bool]:
        return await message.text(), message.ephemeral

    with named_step("4. follow-ups after a reply, each as private as it was sent"):
        reply = await run_act(app=app, act=reply_and_follow_up)
        private = await app.owner.next_follow_up()
        public = await app.owner.next_follow_up()
        assert await shown(reply) == ("reply", False)
        assert await shown(private) == ("only for you", True)
        assert await shown(public) == ("for all", False)
        marked = open_page(browser).locator("article", has_text="Only you can see this")
        assert await marked.locator(".body").all_inner_texts() == ["only for you"]

    with named_step("5. waiting for a follow-up ends when there is only a reply"):
        await app.owner.command("ping")
        with pytest.raises(
            ScenarioHarnessError, match=r"follow-up: none .* within 0\.05 seconds"
        ):
            await app.owner.next_follow_up(timeout_seconds=0.05)


async def test_broken_page(
    app: ScenarioApp, browser: Browser, artifacts_directory: Path
) -> None:
    """
    An error of the browser is told with the problems and command errors so far. What the
    page cannot draw is a problem, and the step's screenshot is taken all the same; when
    that fails as well, both are told.
    """
    page = open_page(browser)
    session = PageSession(
        browser_page=page, server=app.server, command_errors=app.command_errors
    )

    async def perform() -> None:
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
        await session.interact(
            action="press", perform=perform, why_nothing_sent=why_nothing_sent
        )

    async def reply(interaction: BotInteraction) -> None:
        view = discord.ui.View()
        view.add_item(
            discord.ui.Button(label="Party", emoji="<:party:123456789012345678>")
        )
        await interaction.response.send_message("emoji", view=view)

    with (
        app.server.expecting_problem(match=r"emoji .* not supported"),
        pytest.raises(ScenarioHarnessError, match=r"the page broke.*emoji"),
    ):
        async with app.step("1. broken page"):
            await run_act(app=app, act=reply)
    assert "01-broken-page.png" in file_names(artifacts_directory)

    with pytest.raises(ScenarioHarnessError, match=r"the page broke.*emoji") as told:
        # A directory is no screenshot's path.
        await app.owner.screenshot(path=artifacts_directory)
    [note] = told.value.__notes__
    assert note.startswith("no screenshot: ")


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
                await app.owner.next_channel_message()
                # As after a click on an old message.
                await page.locator("#log").evaluate("log => { log.scrollTop = 0; }")
                await channel.send("newest")
                newest = page.locator("article", has_text="newest")
                await app.owner.next_channel_message()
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


async def test_page_reaches_no_other_machine(browser: Browser) -> None:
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


async def test_a_video_is_recorded(
    scenario_settings: Settings, browser: Browser, tmp_path: Path
) -> None:
    """With a video path the scenario leaves a video, and its steps still pass."""
    video_path = tmp_path / "ping.webm"
    async with (
        run_scenario_app(
            settings=scenario_settings,
            browser=browser,
            artifacts_directory=tmp_path / "artifacts",
            video_path=video_path,
        ) as app,
        app.step("1. /ping replies"),
    ):
        await app.owner.command("ping")
    assert video_path.stat().st_size > 0


async def test_a_button_below_a_text(app: ScenarioApp) -> None:
    """Of several buttons with one label the one in the row right after a text is clicked."""
    pressed: list[str] = []

    async def record(*, interaction: BotInteraction, name: str) -> None:
        pressed.append(name)
        await interaction.response.defer()

    async def reply(interaction: BotInteraction) -> None:
        view = discord.ui.LayoutView()
        for name, label in (
            ("first", "Press"),
            ("second", "Press"),
            ("third", "Other"),
            ("fourth", "Press"),
        ):
            view.add_item(discord.ui.TextDisplay(f"the {name}"))
            button = CallbackButton(label=label, on_click=partial(record, name=name))
            view.add_item(discord.ui.ActionRow(button))
        view.add_item(discord.ui.TextDisplay("the fifth"))
        view.add_item(discord.ui.Separator())
        off = CallbackButton(
            label="Off", on_click=partial(record, name="off"), disabled=True
        )
        view.add_item(discord.ui.TextDisplay("the sixth"))
        view.add_item(discord.ui.ActionRow(off))
        view.add_item(discord.ui.TextDisplay("the end"))
        await interaction.response.send_message(view=view)

    message = await run_act(app=app, act=reply)
    await message.click(label="Press", below="second")
    assert pressed == ["second"]
    for below, error in (
        ("third", "no 'Press' in the buttons of the row of 'third'; it has: Other"),
        ("the end", "no 'Press' in the buttons of the row of 'the end'"),
        ("fifth", "no 'Press' in the buttons of the row of 'fifth'"),
        ("the", "7 texts with 'the'"),
        ("seventh", "0 texts with 'seventh'"),
    ):
        with pytest.raises(ScenarioHarnessError, match=error):
            await message.click(label="Press", below=below)
    assert pressed == ["second"]
    with pytest.raises(
        ScenarioHarnessError, match=r"the row of 'sixth' has: Off \(disabled\)$"
    ):
        await message.click(label="Off", below="sixth")


async def test_a_layout_with_a_file(app: ScenarioApp) -> None:
    """A file is shown where a component names it, and goes when an edit drops it."""

    class WithoutFile(discord.ui.LayoutView):
        text: discord.ui.TextDisplay[discord.ui.LayoutView] = discord.ui.TextDisplay(
            "```\n**as typed**\n```\nno file"
        )

    async def drop_file(*, interaction: BotInteraction) -> None:
        await interaction.response.edit_message(view=WithoutFile(), attachments=[])

    async def send_file(interaction: BotInteraction) -> None:
        file = discord.File(io.BytesIO(b"a trace"), filename="trace.txt")
        view = discord.ui.LayoutView()
        view.add_item(
            discord.ui.Container(
                discord.ui.TextDisplay("above"),
                discord.ui.File(file),
                discord.ui.ActionRow(CallbackButton(label="Drop", on_click=drop_file)),
            )
        )
        await interaction.response.send_message(view=view, file=file, ephemeral=True)

    await sync_cog(bot=app.bot, cog=ActCog(act=send_file))
    with named_step("1. the file is in the box, below the text"):
        message = await app.owner.command("act")
        assert message.files == {"trace.txt": b"a trace"}
        assert (await message.text()).splitlines()[:2] == ["above", "trace.txt"]

    with named_step("2. the edit takes it away; a code block shows its text as typed"):
        await message.click(label="Drop")
        assert message.files == {}
        assert await message.text() == "**as typed**\nno file"
