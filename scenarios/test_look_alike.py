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
    require_edited_in_place,
)
from scenarios.harness.errors import ScenarioHarnessError
from scenarios.harness.ids import CHANNEL_ID, GUILD_ID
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


class TestCommands:
    async def test_reply_is_the_returned_message(self, app: ScenarioApp) -> None:
        pong = await app.discord.command("ping")
        assert pong.ephemeral
        assert pong.content.startswith("Pong!")
        assert await pong.text() == pong.content

    async def test_command_menu_lists_synced_commands(self, app: ScenarioApp) -> None:
        menu = await app.discord.command_menu(typed="/")
        assert list(menu) == ["/ping", "/scrape", "/overwatch add", "/overwatch list"]
        assert menu["/ping"] == "Check the bot, database and migration state."
        assert list(await app.discord.command_menu(typed="/over")) == [
            "/overwatch add",
            "/overwatch list",
        ]

    async def test_unknown_command_lists_the_synced_ones(
        self, components_app: ScenarioApp
    ) -> None:
        with pytest.raises(ScenarioHarnessError, match=r"'/nope'.*/ping, /scrape"):
            await components_app.discord.command("nope")
        with pytest.raises(
            ScenarioHarnessError, match=r"'/echo shout'.*/echo say, /echo quiet"
        ):
            await components_app.discord.command("echo shout")

    async def test_subcommand_and_its_option(self, components_app: ScenarioApp) -> None:
        quiet = await components_app.discord.command("echo quiet")
        assert await quiet.text() == "shh"
        assert not await quiet.has_components()
        said = await components_app.discord.command("echo say", text="hi")
        assert await said.text() == "said hi"
        assert await said.has_components()
        clicked = await said.click(label="Again")
        assert await clicked.text() == "second view clicked"

    async def test_unknown_option_lists_the_options(self, app: ScenarioApp) -> None:
        with pytest.raises(
            ScenarioHarnessError, match=r"'nope' in /scrape's.*url, search, pages"
        ):
            await app.discord.command("scrape", nope="x")
        # The command left half typed is not in the way.
        assert (await app.discord.command("ping")).ephemeral

    async def test_number_option_is_held_to_its_range(
        self, components_app: ScenarioApp
    ) -> None:
        counted = await components_app.discord.command("count", number=20)
        assert await counted.text() == "counted 20"
        for wrong in (21, "many"):
            with pytest.raises(ScenarioHarnessError, match=r"number: .* from 1 to 20"):
                await components_app.discord.command("count", number=wrong)

    async def test_missing_required_option_is_not_sent(
        self, components_app: ScenarioApp
    ) -> None:
        with pytest.raises(ScenarioHarnessError, match=r"text: .* needs a value"):
            await components_app.discord.command("echo say")

    async def test_silent_command(self, impatient_app: ScenarioApp) -> None:
        with (
            impatient_app.server.expecting_problem(match="/silent was not answered"),
            pytest.raises(
                ScenarioHarnessError, match="/silent: The application did not respond"
            ),
        ):
            await impatient_app.discord.command("silent")

    async def test_command_that_raises_reports_the_error(
        self, impatient_app: ScenarioApp, mocker: MockerFixture
    ) -> None:
        mocker.patch.object(
            StatusService, "get_status", side_effect=RuntimeError("boom")
        )
        with (
            impatient_app.server.expecting_problem(match="/ping was not answered"),
            pytest.raises(
                ScenarioHarnessError,
                match=r"(?s)application did not respond.*RuntimeError: boom",
            ),
        ):
            await impatient_app.discord.command("ping")

    async def test_refused_edit_is_named(
        self, scenario_settings: Settings, browser: Browser, artifacts_directory: Path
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

    async def test_expected_problem_does_not_raise(self, app: ScenarioApp) -> None:
        async def recover(interaction: BotInteraction) -> None:
            await interaction.response.defer(ephemeral=True, thinking=True)
            with pytest.raises(discord.HTTPException):
                await interaction.edit_original_response(content=TOO_LONG)
            await interaction.edit_original_response(content="shorter")

        await sync_cog(app=app, cog=ActCog(act=recover))
        with app.server.expecting_problem(match="2000 or fewer"):
            reply = await app.discord.command("act")
        assert await reply.text() == "shorter"


class TestShownAfterTheAnswer:
    async def test_page_learns_of_a_message_once_the_bot_does(
        self, app: ScenarioApp, monkeypatch: pytest.MonkeyPatch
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


class TestText:
    async def test_markup_is_shown_as_typed(
        self, app: ScenarioApp, browser: Browser
    ) -> None:
        page = open_page(browser)
        title = await page.title()
        shown = await send_text(app=app, text=MARKUP, suppress_embeds=False)
        assert shown == MARKUP
        assert await page.title() == title
        assert "look-alike" in title
        assert await page.locator("#log b, #log script").count() == 0

    async def test_markup_in_controls_is_shown_as_typed(
        self, app: ScenarioApp, browser: Browser
    ) -> None:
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

        await sync_cog(app=app, cog=ActCog(act=reply))
        message = await app.discord.command("act")
        assert await message.text() == MARKUP
        assert await message.buttons() == [ShownButton(label=MARKUP, disabled=False)]
        assert await message.options(placeholder=MARKUP) == [MARKUP]
        assert "look-alike" in await open_page(browser).title()

    async def test_links(self, app: ScenarioApp) -> None:
        """Only a bare link would get a preview, unless embeds are suppressed."""
        link = "https://a.lv/"
        for text, suppress_embeds, shown in (
            (f"<{link}>", False, link),
            (link, False, f"{link}\nLink preview: {link}"),
            (link, True, link),
        ):
            assert shown == await send_text(
                app=app, text=text, suppress_embeds=suppress_embeds
            )

    async def test_markdown(self, app: ScenarioApp, browser: Browser) -> None:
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
        content = open_page(browser).locator(".content")
        for tag, text in {
            "strong": ["bold both"],
            "em": ["both", "it"],
            "u": ["under"],
            "s": ["gone"],
            "code": ["**code**"],
        }.items():
            assert await content.locator(tag).all_inner_texts() == text


class TestComponents:
    async def test_deferred_reply_becomes_the_prompt(
        self, components_app: ScenarioApp
    ) -> None:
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
        assert (await prompt.options(placeholder="Pick a letter"))[:2] == [
            "Alpha",
            "Beta",
        ]

    async def test_click_edits_the_message(self, components_app: ScenarioApp) -> None:
        prompt = await components_app.discord.command("components")
        clicked = await prompt.click(label="Press")
        require_edited_in_place(message=prompt, answer=clicked)
        assert await clicked.text() == "clicked"
        assert await prompt.text() == "clicked"

    async def test_choose_sends_the_options_value(
        self, components_app: ScenarioApp
    ) -> None:
        prompt = await components_app.discord.command("components")
        for option, text in (("Alpha", "chose a"), ("Beta", "chose b")):
            chosen = await prompt.choose(placeholder="Pick a letter", option=option)
            assert await chosen.text() == text

    async def test_modal_round_trip(self, components_app: ScenarioApp) -> None:
        prompt = await components_app.discord.command("components")
        opened = await prompt.click(label="Open form")
        assert await opened.text() == PROMPT_CONTENT
        assert await components_app.discord.modal_title() == "Echo"
        answered = await components_app.discord.submit_modal(
            values={"First": "one", "Second": "two"}
        )
        assert await answered.text() == "typed one and two"
        assert await components_app.discord.modal_title() is None

    async def test_modal_checks_what_is_typed(
        self, components_app: ScenarioApp
    ) -> None:
        prompt = await components_app.discord.command("components")
        with pytest.raises(ScenarioHarnessError, match="no modal is open"):
            await components_app.discord.submit_modal(values={})
        await prompt.click(label="Open form")
        with pytest.raises(ScenarioHarnessError, match=r"'Third'.*First, Second"):
            await components_app.discord.submit_modal(values={"Third": "x"})
        with pytest.raises(ScenarioHarnessError, match=r"Second: .* is required"):
            await components_app.discord.submit_modal(values={"First": "one"})
        with pytest.raises(ScenarioHarnessError, match="'Echo' is open"):
            await prompt.click(label="Press")

    async def test_new_reply_is_returned(self, components_app: ScenarioApp) -> None:
        prompt = await components_app.discord.command("components")
        refused = await prompt.click(label="Refuse")
        assert (await refused.text(), refused.ephemeral) == ("refused", True)
        with pytest.raises(
            ScenarioHarnessError, match="sent another message, 'refused', instead"
        ):
            require_edited_in_place(message=prompt, answer=refused)
        assert await prompt.text() == PROMPT_CONTENT

    async def test_replaced_view_is_clickable(
        self, components_app: ScenarioApp
    ) -> None:
        prompt = await components_app.discord.command("components")
        swapped = await prompt.click(label="Swap")
        assert await swapped.buttons() == [ShownButton(label="Again", disabled=False)]
        again = await swapped.click(label="Again")
        assert await again.text() == "second view clicked"

    async def test_only_acknowledged_pick_changes_nothing(
        self, components_app: ScenarioApp
    ) -> None:
        prompt = await components_app.discord.command("components")
        same = await prompt.choose(
            placeholder="Pick a letter", option="Only acknowledged"
        )
        assert await same.text() == PROMPT_CONTENT

    async def test_picking_the_same_option_again(
        self, components_app: ScenarioApp
    ) -> None:
        """Assumed, agent_docs/discord_client.md: also after a modal, nothing is sent."""
        prompt = await components_app.discord.command("components")
        await prompt.choose(placeholder="Pick a letter", option="Form")
        await components_app.discord.submit_modal(
            values={"First": "one", "Second": "two"}
        )
        with pytest.raises(ScenarioHarnessError, match=SAME_OPTION_PICKED):
            await prompt.choose(placeholder="Pick a letter", option="Form")
        assert await components_app.discord.modal_title() is None

    async def test_optional_select(self, app: ScenarioApp) -> None:
        select = OptionalSelect()

        async def reply(interaction: BotInteraction) -> None:
            view = discord.ui.View()
            view.add_item(select)
            await interaction.response.send_message(PROMPT_CONTENT, view=view)

        await sync_cog(app=app, cog=ActCog(act=reply))
        prompt = await app.discord.command("act")
        for option in ("Alpha", "Beta"):
            same = await prompt.choose(placeholder="Maybe a letter", option=option)
            assert await same.text() == PROMPT_CONTENT
        with pytest.raises(ScenarioHarnessError, match=OPTIONAL_OPTION_PICKED_AGAIN):
            await prompt.choose(placeholder="Maybe a letter", option="Beta")
        assert select.picks == [["Alpha"], ["Beta"]]

    async def test_range_picker_of_the_bot(self, app: ScenarioApp) -> None:
        """/scrape's two optional selects, on the saved flats page."""
        app.sslv.serve(url=FLATS_URL, html=read_fixture("flats_list.html"))
        prompt = await app.discord.command("scrape", url=FLATS_URL)
        await prompt.choose(placeholder="Add filter", option="Istabas")
        await prompt.choose(placeholder="Istabas: minimum", option="2")
        await prompt.choose(placeholder="Istabas: maximum", option="4")
        ranged = await prompt.click(label="Set")
        assert (await ranged.text()).endswith("\n  Istabas: 2 to 4")

    async def test_select_with_a_new_custom_id_starts_empty(
        self, components_app: ScenarioApp
    ) -> None:
        prompt = await components_app.discord.command("components")
        for _ in range(2):
            redrawn = await prompt.choose(
                placeholder="Pick a letter", option="New select"
            )
            assert await redrawn.text() == PROMPT_CONTENT

    async def test_disabled_button_fails_at_once(
        self, components_app: ScenarioApp
    ) -> None:
        prompt = await components_app.discord.command("components")
        started = time.monotonic()
        with pytest.raises(
            ScenarioHarnessError, match=r"'Off' is disabled.*Press, .*Off \(disabled\)"
        ):
            await prompt.click(label="Off")
        assert time.monotonic() - started < AT_ONCE_SECONDS

    async def test_absent_control_lists_those_present(
        self, components_app: ScenarioApp
    ) -> None:
        prompt = await components_app.discord.command("components")
        started = time.monotonic()
        with pytest.raises(ScenarioHarnessError, match=r"'Nope'.*Press, Open form"):
            await prompt.click(label="Nope")
        with pytest.raises(ScenarioHarnessError, match=r"'Nope'.*Pick a letter"):
            await prompt.choose(placeholder="Nope", option="Alpha")
        with pytest.raises(ScenarioHarnessError, match=r"'Gamma'.*Alpha, Beta"):
            await prompt.choose(placeholder="Pick a letter", option="Gamma")
        assert time.monotonic() - started < AT_ONCE_SECONDS

    async def test_acting_after_a_failed_action(
        self, components_app: ScenarioApp
    ) -> None:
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

    async def test_failed_click(self, impatient_app: ScenarioApp) -> None:
        prompt = await impatient_app.discord.command("components")
        with (
            impatient_app.server.expecting_problem(match="was not answered"),
            pytest.raises(
                ScenarioHarnessError, match="'Silent': This interaction failed"
            ),
        ):
            await prompt.click(label="Silent")

    async def test_failed_modal_stays_open(self, impatient_app: ScenarioApp) -> None:
        prompt = await impatient_app.discord.command("components")
        await prompt.choose(placeholder="Pick a letter", option="Silent form")
        with (
            impatient_app.server.expecting_problem(match="was not answered"),
            pytest.raises(
                ScenarioHarnessError, match=r"'Silent': Something went wrong. Try again"
            ),
        ):
            await impatient_app.discord.submit_modal(values={"Word": "x"})
        assert await impatient_app.discord.modal_title() == "Silent"


class TestChannelMessages:
    async def test_message_with_a_file(self, app: ScenarioApp) -> None:
        await app.bot.get_partial_messageable(CHANNEL_ID).send(
            "hello", file=discord.File(io.BytesIO(b"a,b\n"), filename="x.csv")
        )
        message = await app.discord.next_channel_message()
        assert message.content == "hello"
        assert message.files == {"x.csv": b"a,b\n"}
        assert not message.ephemeral
        assert await message.text() == "hello\nx.csv\n4 bytes"

    async def test_returns_messages_in_order_once_each(self, app: ScenarioApp) -> None:
        channel = app.bot.get_partial_messageable(CHANNEL_ID)
        await channel.send("first")
        await channel.send("second")
        for text in ("first", "second"):
            assert await (await app.discord.next_channel_message()).text() == text

    async def test_times_out_when_nothing_is_sent(self, app: ScenarioApp) -> None:
        with pytest.raises(
            ScenarioHarnessError, match=r"channel message: none .* within 0\.05 seconds"
        ):
            await app.discord.next_channel_message(timeout_seconds=0.05)


class TestFollowUps:
    async def test_follow_ups_after_a_reply(
        self, app: ScenarioApp, browser: Browser
    ) -> None:
        async def reply_and_follow_up(interaction: BotInteraction) -> None:
            await interaction.response.send_message("reply")
            await interaction.followup.send("only for you", ephemeral=True)
            await interaction.followup.send("for all")

        await sync_cog(app=app, cog=ActCog(act=reply_and_follow_up))
        reply = await app.discord.command("act")
        private = await app.discord.next_follow_up()
        public = await app.discord.next_follow_up()

        async def shown(message: ShownMessage) -> tuple[str, bool]:
            return await message.text(), message.ephemeral

        assert await shown(reply) == ("reply", False)
        assert await shown(private) == ("only for you", True)
        assert await shown(public) == ("for all", False)
        marked = open_page(browser).locator("article", has_text="Only you can see this")
        assert await marked.locator(".body").all_inner_texts() == ["only for you"]

    async def test_times_out_when_there_is_none(self, app: ScenarioApp) -> None:
        await app.discord.command("ping")
        with pytest.raises(
            ScenarioHarnessError, match=r"follow-up: none .* within 0\.05 seconds"
        ):
            await app.discord.next_follow_up(timeout_seconds=0.05)


class TestBrowser:
    async def test_browser_error_tells_the_problems(
        self, app: ScenarioApp, browser: Browser
    ) -> None:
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
            await session.interact(
                name="press", act=act, why_nothing_sent=why_nothing_sent
            )

    async def test_missing_page_request_is_blocked(self, browser: Browser) -> None:
        async with open_local_page(browser=browser) as page:
            with pytest.raises(PlaywrightError, match="ERR_BLOCKED_BY_CLIENT"):
                await page.goto("https://example.com/")

    async def test_missing_browser_names_the_command(
        self, monkeypatch: pytest.MonkeyPatch, tmp_path_factory: pytest.TempPathFactory
    ) -> None:
        monkeypatch.setenv(
            "PLAYWRIGHT_BROWSERS_PATH", str(tmp_path_factory.mktemp("browsers"))
        )
        with pytest.raises(pytest.fail.Exception, match="Run `make browser`"):
            async with launch_browser():
                pass

    async def test_what_the_page_cannot_draw_is_a_problem(
        self, app: ScenarioApp, artifacts_directory: Path
    ) -> None:
        async def reply(interaction: BotInteraction) -> None:
            view = discord.ui.View()
            view.add_item(discord.ui.Button(label="Party", emoji="🎉"))
            await interaction.response.send_message("emoji", view=view)

        await sync_cog(app=app, cog=ActCog(act=reply))
        with (
            app.server.expecting_problem(match=r"emoji .* not supported"),
            pytest.raises(ScenarioHarnessError, match=r"the page broke.*emoji"),
        ):
            async with app.step("1. broken page"):
                await app.discord.command("act")
        assert "01-broken-page.png" in file_names(artifacts_directory)
        with pytest.raises(
            ScenarioHarnessError, match=r"the page broke.*emoji"
        ) as told:
            # A directory is no picture's path.
            await app.discord.screenshot(path=artifacts_directory)
        [note] = told.value.__notes__
        assert note.startswith("no picture: ")


class TestSteps:
    async def test_failed_scenario_leaves_its_screenshots_and_messages(
        self, scenario_settings: Settings, browser: Browser, artifacts_directory: Path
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
