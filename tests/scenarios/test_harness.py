import asyncio
import io
from collections.abc import AsyncIterator
from decimal import Decimal
from typing import Any

import discord
import discord.gateway
import discord.http
import httpx
import pytest
from discord import app_commands
from discord.ext import commands
from pytest_mock import MockerFixture
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from scenarios.harness.app import (
    BootedApp,
    recreate_scenario_database,
    run_booted_app,
    scenario_database_exists,
)
from scenarios.harness.discord.server import FakeDiscordServer
from scenarios.harness.errors import ScenarioHarnessError
from scenarios.harness.fake_sslv import FakeSslvSite
from scenarios.harness.ids import (
    CHANNEL_ID,
    GUILD_ID,
    SCENARIO_DATABASE_NAME,
)
from scenarios.harness.legacy import driver
from scenarios.harness.legacy.app import ScenarioApp
from scenarios.harness.legacy.driver import (
    DEFERRED_REPLY,
    MESSAGE_REPLY,
    MODAL_REPLY,
    UPDATE_MESSAGE_REPLY,
    BotMessage,
)
from scenarios.harness.legacy.steps import step
from scenarios.harness.sslv_pages import (
    LIST_URL,
    fixture_list_rows,
    read_fixture,
    with_row_price,
)
from src.app import StatusReport, StatusService
from src.configs import Settings
from src.discord_bot import OverwatchBot
from src.scrapers.sslv.list_parser import parse_listing_rows

REAL_DISCORD_BASE = "https://discord.com/api/v10"
# Fixed, not the patched driver constant: the late reply needs real I/O.
LATE_REPLY_TIMEOUT_SECONDS = 5.0
# A guard: a failing boot ends within about a second.
BOOT_FAILURE_TIMEOUT_SECONDS = 10.0
LOCAL = "127.0.0.1"
# Gateway close code.
AUTHENTICATION_FAILED = 4004
# Long enough for a request that is not held to be answered.
HELD_REQUEST_CHECK_SECONDS = 0.05
SSLV_PAGE = "https://www.ss.lv/lv/scenario/sell/"
SSLV_DETAIL_PREFIX = "https://www.ss.lv/msg/lv/scenario/"
SSLV_FILTER_PAGE = SSLV_PAGE + "filter/"
SSLV_FILTER_PATH = "/lv/scenario/sell/filter/"
SSLV_LIST_PATH = "/lv/scenario/sell/"
FILTERED_HTML = "<p>filtered</p>"
FILTER_FORM = {"topt[8][min]": "", "topt[8][max]": "300"}
PROMPT_CONTENT = "Pick something"


async def create_leftover_scenario_database(*, scenario_settings: Settings) -> None:
    """A scenario database with a stray table, as a crashed earlier run might leave it."""
    await recreate_scenario_database(settings=scenario_settings)
    scenario_engine = create_async_engine(
        scenario_settings.database_url(), poolclass=NullPool
    )
    try:
        async with scenario_engine.begin() as scenario:
            await scenario.execute(text("CREATE TABLE leftover (id integer)"))
    finally:
        await scenario_engine.dispose()


async def stop_the_bot_from_outside(*, app: BootedApp) -> None:
    """End its connection with a close code discord.py gives up on."""
    [running] = [
        task
        for task in asyncio.all_tasks()
        if getattr(task.get_coro(), "__qualname__", "") == "Client.start"
    ]
    await app.bot.ws.close(code=AUTHENTICATION_FAILED)
    await asyncio.wait({running}, timeout=BOOT_FAILURE_TIMEOUT_SECONDS)
    assert running.done()


def assert_nothing_is_left_patched() -> None:
    assert discord.http.Route.BASE == REAL_DISCORD_BASE
    assert (
        str(discord.gateway.DiscordWebSocket.DEFAULT_GATEWAY)
        == "wss://gateway.discord.gg/"
    )


class TestBoot:
    async def test_migrates_scenario_database(
        self, booted_app: BootedApp, head_revision: str
    ) -> None:
        async with booted_app.session_factory() as session:
            assert (
                await session.scalar(text("SELECT current_database()"))
                == SCENARIO_DATABASE_NAME
            )
            assert (
                await session.scalar(text("SELECT version_num FROM alembic_version"))
                == head_revision
            )

    async def test_starts_from_empty_database_when_one_was_left_behind(
        self, scenario_settings: Settings
    ) -> None:
        await create_leftover_scenario_database(scenario_settings=scenario_settings)
        async with (
            run_booted_app(settings=scenario_settings) as app,
            app.session_factory() as session,
        ):
            assert await session.scalar(text("SELECT to_regclass('leftover')")) is None


class TestIsolation:
    async def test_cleans_up_when_scenario_body_raises(
        self, scenario_settings: Settings
    ) -> None:
        with pytest.raises(RuntimeError, match="boom"):
            async with run_booted_app(settings=scenario_settings):
                raise RuntimeError("boom")
        assert_nothing_is_left_patched()
        assert not await scenario_database_exists(settings=scenario_settings)

    async def test_cleans_up_when_boot_raises(
        self, scenario_settings: Settings, mocker: MockerFixture
    ) -> None:
        mocker.patch.object(
            OverwatchBot, "setup_hook", side_effect=RuntimeError("boot boom")
        )
        async with asyncio.timeout(BOOT_FAILURE_TIMEOUT_SECONDS):
            with pytest.raises(RuntimeError, match="boot boom"):
                async with run_booted_app(settings=scenario_settings):
                    pass
        assert_nothing_is_left_patched()
        assert not await scenario_database_exists(settings=scenario_settings)

    @pytest.mark.parametrize(
        "hangs_up",
        [
            pytest.param(False, id="bot waiting for an answer"),
            pytest.param(True, id="bot sleeping before the next attempt"),
        ],
    )
    async def test_cleans_up_when_the_gateway_never_connects(
        self, scenario_settings: Settings, mocker: MockerFixture, hangs_up: bool
    ) -> None:
        connections: list[asyncio.StreamWriter] = []

        def accept(_reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            connections.append(writer)
            if hangs_up:
                writer.close()

        silent_server = await asyncio.start_server(accept, LOCAL, 0)
        # A wait for the next attempt would outlast the guard below.
        mocker.patch("discord.client.ExponentialBackoff.delay", return_value=3600.0)
        port = silent_server.sockets[0].getsockname()[1]
        mocker.patch.object(
            FakeDiscordServer,
            "gateway_url",
            new_callable=mocker.PropertyMock,
            return_value=f"ws://{LOCAL}:{port}/",
        )
        tasks_before = asyncio.all_tasks()
        async with asyncio.timeout(BOOT_FAILURE_TIMEOUT_SECONDS):
            with pytest.raises(
                ScenarioHarnessError, match=r"did not connect .* within 0\.2 seconds"
            ):
                async with run_booted_app(
                    settings=scenario_settings, connect_timeout_seconds=0.2
                ):
                    pass
        assert connections, "the bot never tried the gateway"
        for connection in connections:
            connection.close()
        silent_server.close()
        assert asyncio.all_tasks() <= tasks_before
        assert_nothing_is_left_patched()
        assert not await scenario_database_exists(settings=scenario_settings)

    async def test_failed_assertion_names_what_went_wrong_beside_it(
        self, scenario_settings: Settings
    ) -> None:
        """pytest.fail and pytest.raises raise what is no Exception."""
        with pytest.raises(pytest.fail.Exception, match="nope") as raised:
            async with run_booted_app(settings=scenario_settings) as app:
                with pytest.raises(discord.HTTPException):
                    await app.bot.http.request(
                        discord.http.Route("GET", "/scenario/unknown")
                    )
                await stop_the_bot_from_outside(app=app)
                pytest.fail("nope")
        bot_note, problem_note = raised.value.__notes__
        assert bot_note.startswith("the bot stopped: ConnectionClosed")
        assert "GET /api/v10/scenario/unknown" in problem_note
        assert_nothing_is_left_patched()

    async def test_bot_stopping_fails_a_scenario_that_would_pass(
        self, scenario_settings: Settings
    ) -> None:
        with pytest.raises(discord.ConnectionClosed):
            async with run_booted_app(settings=scenario_settings) as app:
                await stop_the_bot_from_outside(app=app)

    async def test_leaves_no_task_of_the_bot_running(
        self, scenario_settings: Settings
    ) -> None:
        tasks_before = asyncio.all_tasks()
        async with run_booted_app(settings=scenario_settings):
            assert asyncio.all_tasks() > tasks_before
        assert asyncio.all_tasks() <= tasks_before

    async def test_unknown_route_fails_the_scenario(
        self, scenario_settings: Settings
    ) -> None:
        with pytest.raises(
            ScenarioHarnessError, match=r"GET /api/v10/scenario/unknown"
        ):
            async with run_booted_app(settings=scenario_settings) as app:
                with pytest.raises(discord.HTTPException):
                    await app.bot.http.request(
                        discord.http.Route("GET", "/scenario/unknown")
                    )


class TestInvoke:
    async def test_returns_the_recorded_reply(self, legacy_app: ScenarioApp) -> None:
        reply = await legacy_app.discord.invoke("ping")
        assert reply.type == MESSAGE_REPLY
        assert reply.ephemeral is True
        assert reply.content is not None and reply.content.startswith("Pong!")
        assert reply.payload["data"]["content"] == reply.content

    async def test_unknown_command_lists_synced_names(
        self, legacy_app: ScenarioApp
    ) -> None:
        with pytest.raises(ScenarioHarnessError, match=r"'nope'.*ping"):
            await legacy_app.discord.invoke("nope")

    async def test_command_that_raises_reports_the_error(
        self, legacy_app: ScenarioApp, mocker: MockerFixture
    ) -> None:
        mocker.patch.object(
            StatusService, "get_status", side_effect=RuntimeError("boom")
        )
        with pytest.raises(ScenarioHarnessError, match=r"ping.*RuntimeError.*boom"):
            await legacy_app.discord.invoke("ping")

    async def test_missing_reply_times_out_with_a_hint(
        self,
        legacy_app: ScenarioApp,
        mocker: MockerFixture,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(driver, "REPLY_TIMEOUT_SECONDS", 0.05)
        release = asyncio.Event()

        async def hang() -> StatusReport:
            await release.wait()
            return StatusReport(database_ok=True, migration_revision=None)

        mocker.patch.object(StatusService, "get_status", side_effect=hang)
        with pytest.raises(
            ScenarioHarnessError,
            match=r"/ping sent no reply within 0\.05 seconds.*outside the command tree",
        ):
            await legacy_app.discord.invoke("ping")
        # Let the command finish so no task is left pending at teardown.
        release.set()
        async with asyncio.timeout(LATE_REPLY_TIMEOUT_SECONDS):
            # First id holds because `legacy_app` is function-scoped: fresh driver per test.
            await legacy_app.server.wait_for_callback(
                interaction_id=driver.FIRST_INTERACTION_ID
            )


class TestChannelMessages:
    async def test_records_multipart_message_with_file(
        self, legacy_app: ScenarioApp
    ) -> None:
        channel = legacy_app.bot.get_partial_messageable(CHANNEL_ID)
        sent = await channel.send(
            "hello", file=discord.File(io.BytesIO(b"a,b\n"), filename="x.csv")
        )
        message = await legacy_app.discord.wait_for_channel_message()
        assert message.content == "hello"
        assert message.files == {"x.csv": b"a,b\n"}
        # The fake's answer parsed into a real discord.Message.
        assert sent.content == "hello"
        assert [attachment.filename for attachment in sent.attachments] == ["x.csv"]

    async def test_records_json_message_without_file(
        self, legacy_app: ScenarioApp
    ) -> None:
        await legacy_app.bot.get_partial_messageable(CHANNEL_ID).send("plain")
        message = await legacy_app.discord.wait_for_channel_message()
        assert message.content == "plain"
        assert message.files == {}

    async def test_returns_messages_in_order_once_each(
        self, legacy_app: ScenarioApp
    ) -> None:
        channel = legacy_app.bot.get_partial_messageable(CHANNEL_ID)
        await channel.send("first")
        await channel.send("second")
        first = await legacy_app.discord.wait_for_channel_message()
        second = await legacy_app.discord.wait_for_channel_message()
        assert [first.content, second.content] == ["first", "second"]

    async def test_times_out_when_nothing_is_sent(
        self, legacy_app: ScenarioApp
    ) -> None:
        with pytest.raises(
            ScenarioHarnessError, match=r"no message in channel .* within 0\.05 seconds"
        ):
            await legacy_app.discord.wait_for_channel_message(timeout_seconds=0.05)


class TestFakeSslvSite:
    async def test_serves_exact_before_prefix_and_404_otherwise(self) -> None:
        site = FakeSslvSite()
        site.serve_prefix(url_prefix=SSLV_DETAIL_PREFIX, html="<p>prefix</p>")
        site.serve(url=SSLV_DETAIL_PREFIX + "exact.html", html="<p>exact</p>")
        async with httpx.AsyncClient(transport=site.transport) as client:
            exact = await client.get(SSLV_DETAIL_PREFIX + "exact.html")
            prefixed = await client.get(SSLV_DETAIL_PREFIX + "other.html")
            unserved = await client.get(SSLV_PAGE)
        assert (exact.status_code, exact.text) == (200, "<p>exact</p>")
        assert exact.headers["content-type"].startswith("text/html")
        assert (prefixed.status_code, prefixed.text) == (200, "<p>prefix</p>")
        assert unserved.status_code == 404
        assert [str(request.url) for request in site.requests] == [
            SSLV_DETAIL_PREFIX + "exact.html",
            SSLV_DETAIL_PREFIX + "other.html",
            SSLV_PAGE,
        ]

    async def test_every_response_sets_a_session_cookie(self) -> None:
        site = FakeSslvSite()
        site.serve(url=SSLV_PAGE, html="<p>page</p>")
        site.fail(url=SSLV_DETAIL_PREFIX + "failing.html", status_code=404)
        async with httpx.AsyncClient(transport=site.transport) as client:
            responses = [
                await client.get(SSLV_PAGE),
                await client.get(SSLV_DETAIL_PREFIX + "failing.html"),
                await client.get(SSLV_DETAIL_PREFIX + "unserved.html"),
            ]
            # A client that keeps cookies sends it back, so a no-cookie check can fail.
            assert site.requests[-1].headers["cookie"] == "PHPSESSID=scenario"
        for response in responses:
            assert response.headers["set-cookie"] == "PHPSESSID=scenario; Path=/"

    async def test_failure_wins_over_served_page(self) -> None:
        site = FakeSslvSite()
        site.serve(url=SSLV_PAGE, html="<p>page</p>")
        site.fail(url=SSLV_PAGE, status_code=404)
        async with httpx.AsyncClient(transport=site.transport) as client:
            response = await client.get(SSLV_PAGE)
        assert response.status_code == 404

    async def test_holds_requests_while_paused(self) -> None:
        site = FakeSslvSite()
        site.serve(url=SSLV_PAGE, html="<p>page</p>")
        site.pause()
        async with httpx.AsyncClient(transport=site.transport) as client:
            pending = asyncio.create_task(client.get(SSLV_PAGE))
            done, _ = await asyncio.wait({pending}, timeout=HELD_REQUEST_CHECK_SECONDS)
            assert done == set()
            site.resume()
            response = await pending
        assert response.status_code == 200
        assert len(site.requests) == 1


class TestStep:
    def test_failure_carries_the_step_title(self) -> None:
        with pytest.raises(AssertionError) as raised, step("2. /ping replies"):
            raise AssertionError("wrong content")
        assert "scenario step failed: 2. /ping replies" in raised.value.__notes__

    def test_passing_step_is_silent(self) -> None:
        with step("1. boot"):
            pass


class EchoModal(discord.ui.Modal, title="Echo"):
    first: discord.ui.TextInput[discord.ui.Modal] = discord.ui.TextInput(label="First")
    second: discord.ui.TextInput[discord.ui.Modal] = discord.ui.TextInput(
        label="Second"
    )

    async def on_submit(
        self, interaction: discord.Interaction[discord.Client], /
    ) -> None:
        await interaction.response.edit_message(
            content=f"typed {self.first.value} and {self.second.value}"
        )


class SecondView(discord.ui.View):
    @discord.ui.button(label="Again")
    async def again(
        self,
        interaction: discord.Interaction[discord.Client],
        _button: discord.ui.Button[discord.ui.View],
    ) -> None:
        await interaction.response.edit_message(content="second view clicked")


class ComponentsView(discord.ui.View):
    """One select and buttons; each answers naming what it received."""

    @discord.ui.select(
        placeholder="Pick a letter",
        options=[
            discord.SelectOption(label="Alpha", value="a"),
            discord.SelectOption(label="Beta", value="b"),
        ],
    )
    async def letter(
        self,
        interaction: discord.Interaction[discord.Client],
        select: discord.ui.Select[discord.ui.View],
    ) -> None:
        await interaction.response.edit_message(content=f"chose {select.values[0]}")

    @discord.ui.button(label="Press")
    async def press(
        self,
        interaction: discord.Interaction[discord.Client],
        _button: discord.ui.Button[discord.ui.View],
    ) -> None:
        await interaction.response.edit_message(content="clicked")

    @discord.ui.button(label="Open form")
    async def open_form(
        self,
        interaction: discord.Interaction[discord.Client],
        _button: discord.ui.Button[discord.ui.View],
    ) -> None:
        await interaction.response.send_modal(EchoModal())

    @discord.ui.button(label="Refuse")
    async def refuse(
        self,
        interaction: discord.Interaction[discord.Client],
        _button: discord.ui.Button[discord.ui.View],
    ) -> None:
        await interaction.response.send_message("refused", ephemeral=True)

    @discord.ui.button(label="Swap")
    async def swap(
        self,
        interaction: discord.Interaction[discord.Client],
        _button: discord.ui.Button[discord.ui.View],
    ) -> None:
        await interaction.response.edit_message(view=SecondView())


class ComponentsCog(commands.Cog):
    @app_commands.command(name="components", description="Throwaway: a view.")
    async def components(
        self, interaction: discord.Interaction[discord.Client]
    ) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        await interaction.edit_original_response(
            content=PROMPT_CONTENT, view=ComponentsView()
        )


async def sync_throwaway_cog(*, app: ScenarioApp, cog: commands.Cog) -> None:
    await app.bot.add_cog(cog)
    guild = discord.Object(id=GUILD_ID)
    app.bot.tree.copy_global_to(guild=guild)
    await app.bot.tree.sync(guild=guild)


@pytest.fixture
async def components_app(legacy_app: ScenarioApp) -> AsyncIterator[ScenarioApp]:
    """The scenario app with the throwaway /components command synced."""
    await sync_throwaway_cog(app=legacy_app, cog=ComponentsCog())
    yield legacy_app


async def open_prompt(*, app: ScenarioApp) -> BotMessage:
    reply = await app.discord.invoke("components")
    return await app.discord.wait_for_original_response(reply=reply)


def component_labels(*, components: list[dict[str, Any]]) -> list[str]:
    return [
        component.get("label") or component.get("placeholder") or ""
        for row in components
        for component in row["components"]
    ]


class TestComponents:
    async def test_deferred_reply_then_original_response(
        self, components_app: ScenarioApp
    ) -> None:
        reply = await components_app.discord.invoke("components")
        assert reply.type == DEFERRED_REPLY
        assert reply.ephemeral is True
        message = await components_app.discord.wait_for_original_response(reply=reply)
        assert message.content == PROMPT_CONTENT
        assert component_labels(components=message.components) == [
            "Pick a letter",
            "Press",
            "Open form",
            "Refuse",
            "Swap",
        ]

    async def test_click_reaches_the_button_callback(
        self, components_app: ScenarioApp
    ) -> None:
        message = await open_prompt(app=components_app)
        reply = await components_app.discord.click(message=message, label="Press")
        assert (reply.type, reply.content) == (UPDATE_MESSAGE_REPLY, "clicked")

    async def test_choose_reaches_the_select_callback(
        self, components_app: ScenarioApp
    ) -> None:
        message = await open_prompt(app=components_app)
        by_value = await components_app.discord.choose(
            message=message, placeholder="Pick a letter", value="a"
        )
        by_label = await components_app.discord.choose(
            message=message, placeholder="Pick a letter", value="Beta"
        )
        assert (by_value.type, by_value.content) == (UPDATE_MESSAGE_REPLY, "chose a")
        assert by_label.content == "chose b"

    async def test_modal_round_trip(self, components_app: ScenarioApp) -> None:
        message = await open_prompt(app=components_app)
        modal = await components_app.discord.click(message=message, label="Open form")
        assert modal.type == MODAL_REPLY
        reply = await components_app.discord.submit_modal(
            message=message, modal=modal, values=["one", "two"]
        )
        assert (reply.type, reply.content) == (
            UPDATE_MESSAGE_REPLY,
            "typed one and two",
        )

    async def test_new_ephemeral_message_reads_as_a_reply(
        self, components_app: ScenarioApp
    ) -> None:
        message = await open_prompt(app=components_app)
        reply = await components_app.discord.click(message=message, label="Refuse")
        assert (reply.type, reply.content, reply.ephemeral) == (
            MESSAGE_REPLY,
            "refused",
            True,
        )

    async def test_replaced_view_is_clickable(
        self, components_app: ScenarioApp
    ) -> None:
        message = await open_prompt(app=components_app)
        swapped = await components_app.discord.click(message=message, label="Swap")
        picker = components_app.discord.message_from(reply=swapped, previous=message)
        assert picker.id == message.id
        assert picker.content == PROMPT_CONTENT
        assert component_labels(components=picker.components) == ["Again"]
        reply = await components_app.discord.click(message=picker, label="Again")
        assert reply.content == "second view clicked"

    async def test_unknown_label_lists_the_labels_present(
        self, components_app: ScenarioApp
    ) -> None:
        message = await open_prompt(app=components_app)
        with pytest.raises(
            ScenarioHarnessError, match=r"'Nope'.*Press, Open form, Refuse, Swap"
        ):
            await components_app.discord.click(message=message, label="Nope")

    async def test_unknown_option_lists_the_options_present(
        self, components_app: ScenarioApp
    ) -> None:
        message = await open_prompt(app=components_app)
        with pytest.raises(ScenarioHarnessError, match=r"'Gamma'.*Alpha \(a\)"):
            await components_app.discord.choose(
                message=message, placeholder="Pick a letter", value="Gamma"
            )


class EchoCog(commands.Cog):
    echo = app_commands.Group(name="echo", description="Throwaway: subcommands.")

    @echo.command(name="say", description="Throwaway: repeat the text.")
    async def say(
        self, interaction: discord.Interaction[discord.Client], text: str
    ) -> None:
        await interaction.response.send_message(
            f"said {text}", view=SecondView(), ephemeral=True
        )

    @echo.command(name="quiet", description="Throwaway: say nothing much.")
    async def quiet(self, interaction: discord.Interaction[discord.Client]) -> None:
        await interaction.response.send_message("shh", ephemeral=True)


@pytest.fixture
async def subcommands_app(legacy_app: ScenarioApp) -> AsyncIterator[ScenarioApp]:
    """The scenario app with the throwaway /echo group synced."""
    await sync_throwaway_cog(app=legacy_app, cog=EchoCog())
    yield legacy_app


class TestSubcommands:
    async def test_name_with_a_space_invokes_the_subcommand(
        self, subcommands_app: ScenarioApp
    ) -> None:
        quiet = await subcommands_app.discord.invoke("echo quiet")
        assert quiet.content == "shh"

    async def test_unknown_subcommand_lists_the_subcommands(
        self, subcommands_app: ScenarioApp
    ) -> None:
        with pytest.raises(ScenarioHarnessError, match=r"'shout'.*/echo.*say, quiet"):
            await subcommands_app.discord.invoke("echo shout")


class TestMessageSent:
    async def test_view_sent_in_a_new_message_is_clickable(
        self, subcommands_app: ScenarioApp
    ) -> None:
        said = await subcommands_app.discord.invoke("echo say", text="hi")
        message = subcommands_app.discord.message_sent(reply=said)
        assert message.content == "said hi"
        assert component_labels(components=message.components) == ["Again"]
        reply = await subcommands_app.discord.click(message=message, label="Again")
        assert reply.content == "second view clicked"

    async def test_message_sent_refuses_a_reply_of_another_type(
        self, components_app: ScenarioApp
    ) -> None:
        deferred = await components_app.discord.invoke("components")
        with pytest.raises(ScenarioHarnessError, match=r"type 5 .*\(type 4\)"):
            components_app.discord.message_sent(reply=deferred)


async def get_post_get_filter_page(
    *, client: httpx.AsyncClient
) -> tuple[httpx.Response, httpx.Response, httpx.Response]:
    """GET filter/, POST FILTER_FORM, GET filter/ on `client`'s own cookie jar."""
    first = await client.get(SSLV_FILTER_PAGE)
    posted = await client.post(SSLV_FILTER_PAGE, data=FILTER_FORM)
    filtered = await client.get(SSLV_FILTER_PAGE)
    return first, posted, filtered


class TestFakeSslvFilter:
    async def test_get_post_get_serves_the_filtered_page(self) -> None:
        site = FakeSslvSite()
        site.serve_filter(list_url=SSLV_PAGE, html=FILTERED_HTML)
        async with httpx.AsyncClient(transport=site.transport) as client:
            first, posted, filtered = await get_post_get_filter_page(client=client)
        assert (first.status_code, first.headers["location"]) == (302, SSLV_LIST_PATH)
        assert "PHPSESSID=" in first.headers["set-cookie"]
        assert (posted.status_code, posted.headers["location"]) == (
            302,
            SSLV_FILTER_PATH,
        )
        assert (filtered.status_code, filtered.text) == (200, FILTERED_HTML)
        assert site.filter_posts == [FILTER_FORM]

    async def test_post_without_session_stores_nothing(self) -> None:
        site = FakeSslvSite()
        site.serve_filter(list_url=SSLV_PAGE, html=FILTERED_HTML)
        async with httpx.AsyncClient(transport=site.transport) as client:
            posted = await client.post(SSLV_FILTER_PAGE, data=FILTER_FORM)
            await client.get(SSLV_FILTER_PAGE)
            after = await client.get(SSLV_FILTER_PAGE)
        assert posted.status_code == 302
        assert (after.status_code, after.headers["location"]) == (302, SSLV_LIST_PATH)
        assert site.filter_posts == [FILTER_FORM]

    async def test_two_sessions_are_separate(self) -> None:
        site = FakeSslvSite()
        site.serve_filter(list_url=SSLV_PAGE, html=FILTERED_HTML)
        async with (
            httpx.AsyncClient(transport=site.transport) as filtering,
            httpx.AsyncClient(transport=site.transport) as other,
        ):
            *_, filtered = await get_post_get_filter_page(client=filtering)
            await other.get(SSLV_FILTER_PAGE)
            unfiltered = await other.get(SSLV_FILTER_PAGE)
            assert filtering.cookies["PHPSESSID"] != other.cookies["PHPSESSID"]
        assert filtered.status_code == 200
        assert (unfiltered.status_code, unfiltered.headers["location"]) == (
            302,
            SSLV_LIST_PATH,
        )


class TestWithRowPrice:
    def test_list_parser_reads_the_new_price_for_that_row_only(self) -> None:
        html = read_fixture("video_list_filtered.html")
        ads, _ = fixture_list_rows(html=html)
        changed_id = ads[1].source_id
        original = parse_listing_rows(html=html, page_url=LIST_URL).rows
        changed = parse_listing_rows(
            html=with_row_price(html=html, source_id=changed_id, price_text="999  €"),
            page_url=LIST_URL,
        ).rows
        assert [row.source_id for row in changed] == [row.source_id for row in original]
        for before, after in zip(original, changed, strict=True):
            if before.source_id == changed_id:
                assert (after.price, after.currency) == (Decimal(999), "EUR")
                assert before.price != Decimal(999)
            else:
                assert after == before
