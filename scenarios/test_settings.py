import asyncio
from datetime import timedelta

import pytest
from sqlalchemy import text

from scenarios.harness.app import ScenarioApp
from scenarios.harness.discord.owner import ShownMessage
from scenarios.harness.ephemeral_command import run_ephemeral
from scenarios.harness.redraw import click_to_redraw, require_redrawn
from scenarios.harness.sslv_pages import (
    DETAIL_HTML,
    DETAIL_URL_PREFIX,
    SEARCH_HTML,
    SITE_WIDE_SEARCH_URL,
)

EDIT_SELECT = "Edit setting"
SHALLOW_INTERVAL = "Shallow scan interval"
DEFAULT_SETTINGS = (
    "## Settings\n**Shallow scan interval:** 1h\n**Deep scan interval:** 24h"
    "\n**Log retention:** 90d"
)


@pytest.fixture
def seconds_between_scheduler_wakes() -> float:
    return 0.1


async def submit_shallow_interval(
    *, app: ScenarioApp, settings: ShownMessage, value: str
) -> None:
    """Pick the setting, fill its window and submit; the message is redrawn."""
    await settings.choose(placeholder=EDIT_SELECT, option=SHALLOW_INTERVAL)
    assert await app.owner.modal_title() == SHALLOW_INTERVAL
    answer = await app.owner.submit_modal(values={"New value": value})
    require_redrawn(message=settings, answer=answer, action=f"interval {value}")


async def move_scans_back(*, app: ScenarioApp, duration: timedelta) -> None:
    """As if every scan had started that much earlier."""
    async with app.session_factory() as session:
        await session.execute(
            text(
                "UPDATE scans SET started_at = started_at - CAST(:duration AS interval)"
            ),
            {"duration": duration},
        )
        await session.commit()


async def stored_scans(*, app: ScenarioApp) -> list[tuple[str, str]]:
    """Kind and status of every scan."""
    async with app.session_factory() as session:
        scans = await session.execute(
            text("SELECT kind, status FROM scans ORDER BY id")
        )
        return [(kind, status) for kind, status in scans]


def shown_scans(message: ShownMessage) -> list[str]:
    """The line of each listed scan that says its kind and how it went."""
    return [
        line
        for shown in message.texts
        for line in shown.splitlines()
        if " scan** · " in line
    ]


async def test_settings(app: ScenarioApp) -> None:
    """
    1. A search is watched; its first deep scan ends.
    2. /settings: every setting with its default, a select of them.
    3. Half an hour later nothing is due. An interval that is no time is refused,
       nothing changes.
    4. The same setting again, now 20m: a shallow scan starts by itself.
    5. Two days later both kinds are due: only a deep scan starts.
    6. /workers history lists all three; the shallow one can be hidden and shown.
    """
    app.sslv.serve(url=SITE_WIDE_SEARCH_URL, html=SEARCH_HTML)
    app.sslv.serve_prefix(url_prefix=DETAIL_URL_PREFIX, html=DETAIL_HTML)

    async with app.step("1. a search is watched, its first deep scan ends"):
        await app.owner.command("overwatch add", search="rtx 3060")
        await app.wait_for_scans_to_end()
        assert await stored_scans(app=app) == [("deep", "finished")]

    async with app.step("2. /settings shows every setting"):
        settings = await run_ephemeral(app=app, command="settings")
        assert settings.texts == [DEFAULT_SETTINGS]
        assert await settings.options(placeholder=EDIT_SELECT) == [
            SHALLOW_INTERVAL,
            "Deep scan interval",
            "Log retention",
        ]

    async with app.step("3. a value that is no time is refused, nothing changes"):
        await move_scans_back(app=app, duration=timedelta(minutes=30))
        await submit_shallow_interval(app=app, settings=settings, value="soon")
        refused = await app.owner.next_follow_up()
        assert refused.ephemeral
        assert refused.content == (
            "Shallow scan interval: give a time such as 90m, 2h or 1d."
        )
        assert settings.texts == [DEFAULT_SETTINGS]
        assert await stored_scans(app=app) == [("deep", "finished")]

    async with app.step("4. every 20 minutes instead: a shallow scan starts by itself"):
        held_list = app.sslv.hold(url=SITE_WIDE_SEARCH_URL)
        await submit_shallow_interval(app=app, settings=settings, value="20m")
        assert settings.texts == [DEFAULT_SETTINGS.replace("1h", "20m")]
        await asyncio.wait_for(held_list.requested.wait(), timeout=5)
        running = await run_ephemeral(app=app, command="workers running")
        [shown_scan] = shown_scans(running)
        assert shown_scan.startswith("**Shallow scan** · opening the list · ")
        held_list.release()
        await app.wait_for_scans_to_end()

    async with app.step("5. two days later both are due: only a deep scan starts"):
        held_list = app.sslv.hold(url=SITE_WIDE_SEARCH_URL)
        await move_scans_back(app=app, duration=timedelta(days=2))
        await asyncio.wait_for(held_list.requested.wait(), timeout=5)
        await click_to_redraw(message=running, label="Refresh")
        [shown_scan] = shown_scans(running)
        assert shown_scan.startswith("**Deep scan** · opening the list · ")
        held_list.release()
        await app.wait_for_scans_to_end()
        assert await stored_scans(app=app) == [
            ("deep", "finished"),
            ("shallow", "finished"),
            ("deep", "finished"),
        ]

    async with app.step("6. /workers history hides the shallow scan, and shows it"):
        history = await run_ephemeral(app=app, command="workers history")
        all_scans = shown_scans(history)
        assert [shown.partition(" · ")[0] for shown in all_scans] == [
            "**Deep scan**",
            "**Shallow scan**",
            "**Deep scan**",
        ]
        await click_to_redraw(message=history, label="Hide shallow scans")
        assert shown_scans(history) == [all_scans[0], all_scans[2]]
        await click_to_redraw(message=history, label="Show shallow scans")
        assert shown_scans(history) == all_scans
