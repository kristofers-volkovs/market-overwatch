import asyncio
import io

import aiohttp
import discord
import discord.http
import httpx
import pytest
from pytest_mock import MockerFixture
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from src.app import StatusReport, StatusService
from src.configs import Settings
from src.discord_bot import OverwatchBot
from tests.scenarios.harness import driver, step
from tests.scenarios.harness.app import (
    ScenarioApp,
    recreate_scenario_database,
    run_scenario_app,
    scenario_database_exists,
)
from tests.scenarios.harness.errors import ScenarioHarnessError
from tests.scenarios.harness.fake_discord import FakeDiscordServer
from tests.scenarios.harness.fake_sslv import FakeSslvSite
from tests.scenarios.harness.ids import (
    CHANNEL_ID,
    GUILD_ID,
    OTHER_USER_ID,
    SCENARIO_DATABASE_NAME,
    USER_ID,
)

pytestmark = pytest.mark.scenario

REAL_DISCORD_BASE = "https://discord.com/api/v10"
# Fixed, not the patched driver constant: the late reply needs real I/O.
LATE_REPLY_TIMEOUT_SECONDS = 5.0
# Long enough for a request that is not held to be answered.
HELD_REQUEST_CHECK_SECONDS = 0.05
SSLV_PAGE = "https://www.ss.lv/lv/scenario/sell/"
SSLV_DETAIL_PREFIX = "https://www.ss.lv/msg/lv/scenario/"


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


class TestBoot:
    async def test_migrates_scenario_database(
        self, app: ScenarioApp, head_revision: str
    ) -> None:
        async with app.session_factory() as session:
            assert (
                await session.scalar(text("SELECT current_database()"))
                == SCENARIO_DATABASE_NAME
            )
            assert (
                await session.scalar(text("SELECT version_num FROM alembic_version"))
                == head_revision
            )

    async def test_syncs_commands_to_configured_guild(self, app: ScenarioApp) -> None:
        commands = app.server.synced_commands(guild_id=GUILD_ID)
        assert [command["name"] for command in commands] == ["ping", "scrape"]
        assert all("id" in command for command in commands)

    async def test_no_unknown_routes_during_boot(self, app: ScenarioApp) -> None:
        assert app.server.unknown_requests == []

    async def test_starts_from_empty_database_when_one_was_left_behind(
        self, scenario_settings: Settings
    ) -> None:
        await create_leftover_scenario_database(scenario_settings=scenario_settings)
        async with (
            run_scenario_app(settings=scenario_settings) as app,
            app.session_factory() as session,
        ):
            assert await session.scalar(text("SELECT to_regclass('leftover')")) is None


class TestIsolation:
    async def test_routes_point_at_fake_then_are_restored(
        self, scenario_settings: Settings
    ) -> None:
        async with run_scenario_app(settings=scenario_settings) as app:
            assert app.server.base_url == discord.http.Route.BASE
            assert app.server.base_url.startswith("http://127.0.0.1:")
        assert discord.http.Route.BASE == REAL_DISCORD_BASE

    async def test_cleans_up_when_scenario_body_raises(
        self, scenario_settings: Settings
    ) -> None:
        with pytest.raises(RuntimeError, match="boom"):
            async with run_scenario_app(settings=scenario_settings):
                raise RuntimeError("boom")
        assert discord.http.Route.BASE == REAL_DISCORD_BASE
        assert not await scenario_database_exists(settings=scenario_settings)

    async def test_cleans_up_when_boot_raises(
        self, scenario_settings: Settings, mocker: MockerFixture
    ) -> None:
        mocker.patch.object(
            OverwatchBot, "setup_hook", side_effect=RuntimeError("boot boom")
        )
        with pytest.raises(RuntimeError, match="boot boom"):
            async with run_scenario_app(settings=scenario_settings):
                pass
        assert discord.http.Route.BASE == REAL_DISCORD_BASE
        assert not await scenario_database_exists(settings=scenario_settings)

    async def test_unknown_route_fails_the_scenario(
        self, scenario_settings: Settings
    ) -> None:
        with pytest.raises(
            ScenarioHarnessError, match=r"GET /api/v10/scenario/unknown"
        ):
            async with run_scenario_app(settings=scenario_settings) as app:
                with pytest.raises(discord.HTTPException):
                    await app.bot.http.request(
                        discord.http.Route("GET", "/scenario/unknown")
                    )


class TestFakeDiscordServer:
    async def test_records_empty_json_body_on_unknown_route(self) -> None:
        server = FakeDiscordServer()
        await server.start()
        try:
            async with (
                aiohttp.ClientSession() as client,
                client.post(
                    f"{server.base_url}/scenario/empty",
                    data=b"",
                    headers={"content-type": "application/json"},
                ) as response,
            ):
                assert response.status == 404
            [recorded] = server.unknown_requests
            assert recorded.path == "/api/v10/scenario/empty"
            assert recorded.body is None
        finally:
            await server.stop()


class TestInvoke:
    async def test_returns_the_recorded_reply(self, app: ScenarioApp) -> None:
        reply = await app.discord.invoke("ping")
        assert reply.type == 4
        assert reply.ephemeral is True
        assert reply.content is not None and reply.content.startswith("Pong!")
        assert reply.payload["data"]["content"] == reply.content

    async def test_unknown_command_lists_synced_names(self, app: ScenarioApp) -> None:
        with pytest.raises(ScenarioHarnessError, match=r"'nope'.*ping"):
            await app.discord.invoke("nope")

    async def test_command_that_raises_reports_the_error(
        self, app: ScenarioApp, mocker: MockerFixture
    ) -> None:
        mocker.patch.object(
            StatusService, "get_status", side_effect=RuntimeError("boom")
        )
        with pytest.raises(ScenarioHarnessError, match=r"ping.*RuntimeError.*boom"):
            await app.discord.invoke("ping")

    async def test_missing_reply_times_out_with_a_hint(
        self,
        app: ScenarioApp,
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
            await app.discord.invoke("ping")
        # Let the command finish so no task is left pending at teardown.
        release.set()
        async with asyncio.timeout(LATE_REPLY_TIMEOUT_SECONDS):
            # First id holds because `app` is function-scoped: fresh driver per test.
            await app.server.wait_for_callback(
                interaction_id=driver.FIRST_INTERACTION_ID
            )

    async def test_registered_commands_expose_the_sync(self, app: ScenarioApp) -> None:
        assert [c["name"] for c in app.discord.registered_commands] == [
            "ping",
            "scrape",
        ]

    async def test_invoke_as_sends_the_given_user(self, app: ScenarioApp) -> None:
        refused = await app.discord.invoke_as(
            OTHER_USER_ID, "scrape", url="https://example.com/"
        )
        owner = await app.discord.invoke_as(
            USER_ID, "scrape", url="https://example.com/"
        )
        assert refused.content == "This bot answers only its owner."
        assert owner.content is not None
        assert owner.content.startswith("Cannot scrape that URL:")


class TestChannelMessages:
    async def test_records_multipart_message_with_file(self, app: ScenarioApp) -> None:
        channel = app.bot.get_partial_messageable(CHANNEL_ID)
        sent = await channel.send(
            "hello", file=discord.File(io.BytesIO(b"a,b\n"), filename="x.csv")
        )
        message = await app.discord.wait_for_channel_message()
        assert message.content == "hello"
        assert message.files == {"x.csv": b"a,b\n"}
        # The fake's answer parsed into a real discord.Message.
        assert sent.content == "hello"
        assert [attachment.filename for attachment in sent.attachments] == ["x.csv"]

    async def test_records_json_message_without_file(self, app: ScenarioApp) -> None:
        await app.bot.get_partial_messageable(CHANNEL_ID).send("plain")
        message = await app.discord.wait_for_channel_message()
        assert message.content == "plain"
        assert message.files == {}

    async def test_returns_messages_in_order_once_each(self, app: ScenarioApp) -> None:
        channel = app.bot.get_partial_messageable(CHANNEL_ID)
        await channel.send("first")
        await channel.send("second")
        first = await app.discord.wait_for_channel_message()
        second = await app.discord.wait_for_channel_message()
        assert [first.content, second.content] == ["first", "second"]

    async def test_times_out_when_nothing_is_sent(self, app: ScenarioApp) -> None:
        with pytest.raises(
            ScenarioHarnessError, match=r"no message in channel .* within 0\.05 seconds"
        ):
            await app.discord.wait_for_channel_message(timeout_seconds=0.05)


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
            # A client that keeps cookies sends it back, so step 7 can fail.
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
