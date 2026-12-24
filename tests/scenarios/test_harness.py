import asyncio
from decimal import Decimal
from pathlib import Path
from typing import Protocol

import discord
import discord.gateway
import discord.http
import httpx
import pytest
from pytest_mock import MockerFixture
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

from scenarios.harness.app import BootedApp, run_booted_app
from scenarios.harness.database import (
    database_exists,
    drop_database,
    recreate_database,
)
from scenarios.harness.discord.owner import position_of
from scenarios.harness.discord.server import FakeDiscordServer
from scenarios.harness.errors import ScenarioHarnessError
from scenarios.harness.fake_sslv import FakeSslvSite
from scenarios.harness.ids import SCENARIO_DATABASE_NAME
from scenarios.harness.sslv_pages import (
    LIST_URL,
    fixture_list_rows,
    read_fixture,
    with_row_price,
)
from scenarios.harness.steps import ScenarioSteps, empty_directory, screenshot_name
from src.configs import Settings
from src.discord_bot import OverwatchBot
from src.scrapers.sslv.list_parser import parse_listing_rows

REAL_DISCORD_BASE = "https://discord.com/api/v10"
REAL_ON_ERROR = {
    view_class: view_class.on_error
    for view_class in (discord.ui.View, discord.ui.Modal)
}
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


class ChangeDatabase(Protocol):
    async def __call__(self, *, settings: Settings) -> None: ...


async def create_leftover_scenario_database(*, scenario_settings: Settings) -> None:
    """A scenario database with a stray table, as a crashed earlier run might leave it."""
    await recreate_database(settings=scenario_settings)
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
    for view_class, on_error in REAL_ON_ERROR.items():
        assert view_class.on_error is on_error


class TestDatabase:
    @pytest.mark.parametrize("change", [recreate_database, drop_database])
    @pytest.mark.parametrize("name", ["market_overwatch", "market_overwatch_test_2"])
    async def test_a_real_database_is_never_dropped(
        self, settings: Settings, change: ChangeDatabase, name: str
    ) -> None:
        # Nothing answers there, so a missing refusal could do no harm either.
        elsewhere = settings.model_copy(
            update={"POSTGRES_DB": name, "POSTGRES_HOST": "nowhere.invalid"}
        )
        with pytest.raises(ScenarioHarnessError, match=f"'{name}' is not dropped"):
            await change(settings=elsewhere)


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
        assert not await database_exists(settings=scenario_settings)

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
        assert not await database_exists(settings=scenario_settings)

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
        assert not await database_exists(settings=scenario_settings)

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


class TestPositionOf:
    def test_finds_the_only_one_of_that_name(self) -> None:
        assert position_of(name="b", names=["a", "b", "a"], place="the list") == 1

    @pytest.mark.parametrize(
        ("name", "names", "told"),
        [
            ("a", ["a", "b", "a"], "2 'a' in the list; it has: a, b, a"),
            ("c", ["a", "b"], "no 'c' in the list; it has: a, b"),
            ("c", [], "no 'c' in the list; it has: nothing"),
        ],
    )
    def test_any_other_count_is_an_error(
        self, name: str, names: list[str], told: str
    ) -> None:
        with pytest.raises(ScenarioHarnessError, match=f"^{told}$"):
            position_of(name=name, names=names, place="the list")


class TestScreenshotName:
    @pytest.mark.parametrize(
        ("title", "name"),
        [
            ("2. /ping replies: health?", "02-ping-replies-health.png"),
            ("20 pages at most", "02-20-pages-at-most.png"),
            ("2. " + "long " * 30, "02" + "-long" * 14 + "-lon.png"),
        ],
    )
    def test_is_a_plain_file_name(self, title: str, name: str) -> None:
        assert screenshot_name(number=2, title=title) == name
        assert len(name) <= 80


def file_names(directory: Path) -> list[str]:
    return sorted(path.name for path in directory.iterdir())


async def write_picture(*, path: Path) -> None:
    await asyncio.to_thread(path.write_bytes, b"picture")


async def fail_to_take_a_picture(*, path: Path) -> None:
    error = OSError(f"no picture at {path.name}")
    error.add_note("why there is none")
    raise error


class TestScreenshotSteps:
    async def test_each_step_leaves_a_screenshot(self, tmp_path: Path) -> None:
        steps = ScenarioSteps(directory=tmp_path, take_screenshot=write_picture)
        async with steps.step("1. boot"):
            assert file_names(tmp_path) == []
        async with steps.step("2. /ping"):
            pass
        assert file_names(tmp_path) == [
            "01-boot.png",
            "02-ping.png",
        ]

    @pytest.mark.parametrize("error_type", [AssertionError, pytest.fail.Exception])
    async def test_failing_step_leaves_a_screenshot_and_its_title(
        self, tmp_path: Path, error_type: type[BaseException]
    ) -> None:
        steps = ScenarioSteps(directory=tmp_path, take_screenshot=write_picture)
        with pytest.raises(error_type) as raised:
            async with steps.step("1. /ping"):
                raise error_type("wrong")
        assert raised.value.__notes__ == ["scenario step failed: 1. /ping"]
        assert file_names(tmp_path) == ["01-ping.png"]

    async def test_broken_screenshot_does_not_hide_the_failure(
        self, tmp_path: Path
    ) -> None:
        steps = ScenarioSteps(
            directory=tmp_path, take_screenshot=fail_to_take_a_picture
        )
        with pytest.raises(AssertionError, match="wrong") as raised:
            async with steps.step("1. /ping"):
                raise AssertionError("wrong")
        assert raised.value.__notes__ == [
            "scenario step failed: 1. /ping",
            "at its screenshot: OSError: no picture at 01-ping.png\nwhy there is none",
        ]

    async def test_broken_screenshot_fails_a_step_that_passed(
        self, tmp_path: Path
    ) -> None:
        steps = ScenarioSteps(
            directory=tmp_path, take_screenshot=fail_to_take_a_picture
        )
        with pytest.raises(OSError, match="no picture") as raised:
            async with steps.step("1. /ping"):
                pass
        assert raised.value.__notes__ == [
            "why there is none",
            "at the screenshot after scenario step: 1. /ping",
        ]

    async def test_next_run_replaces_the_screenshots(self, tmp_path: Path) -> None:
        directory = tmp_path / "artifacts" / "test_ping"
        for title in ("1. old", "1. new"):
            empty_directory(directory)
            steps = ScenarioSteps(directory=directory, take_screenshot=write_picture)
            async with steps.step(title):
                pass
        assert file_names(directory) == ["01-new.png"]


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
