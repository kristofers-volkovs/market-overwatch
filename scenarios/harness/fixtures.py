"""Scenario fixtures: settings for the scenario database and a booted application.

A pytest plugin, registered by the repository-root `conftest.py` for the scenarios and
the harness tests.
"""

from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from playwright.async_api import Browser
from pydantic import SecretStr

from scenarios.harness.app import (
    BootedApp,
    ScenarioApp,
    run_booted_app,
    run_scenario_app,
)
from scenarios.harness.browser import launch_browser
from scenarios.harness.ids import (
    GUILD_ID,
    SCENARIO_DATABASE_NAME,
    SCENARIO_TOKEN,
)
from scenarios.harness.steps import ARTIFACTS_DIRECTORY
from src.app import SCHEDULER_WAKE_SECONDS
from src.configs import Settings


def pytest_addoption(parser: pytest.Parser) -> None:
    parser.addoption(
        "--record-video",
        type=Path,
        help="record the one scenario that runs, slowed down, to this .webm file",
    )


@pytest.fixture(scope="session")
def scenario_settings(settings: Settings) -> Settings:
    return settings.model_copy(
        update={
            "POSTGRES_DB": SCENARIO_DATABASE_NAME,
            "DISCORD_BOT_TOKEN": SecretStr(SCENARIO_TOKEN),
            "DISCORD_GUILD_ID": GUILD_ID,
        }
    )


@pytest.fixture
async def booted_app(scenario_settings: Settings) -> AsyncIterator[BootedApp]:
    """The real application connected to the fake Discord, booted fresh for one test."""
    async with run_booted_app(settings=scenario_settings) as app:
        yield app


@pytest.fixture(scope="session")
async def browser() -> AsyncIterator[Browser]:
    async with launch_browser() as launched:
        yield launched


@pytest.fixture
def artifacts_directory(request: pytest.FixtureRequest) -> Path:
    """Where the test's screenshots and `messages.json` go.

    What is under `ARTIFACTS_DIRECTORY` counts as sent by the bot, so tests of the
    harness itself override this.
    """
    name: str = request.node.name
    return ARTIFACTS_DIRECTORY / name


@pytest.fixture
def scheduler_wake_seconds() -> float:
    """As in real use; a scenario of the scheduler overrides it to wait less."""
    return SCHEDULER_WAKE_SECONDS


@pytest.fixture
async def app(
    request: pytest.FixtureRequest,
    scenario_settings: Settings,
    browser: Browser,
    artifacts_directory: Path,
    scheduler_wake_seconds: float,
) -> AsyncIterator[ScenarioApp]:
    """The real application and the owner at its page, booted fresh for one scenario."""
    async with run_scenario_app(
        settings=scenario_settings,
        browser=browser,
        artifacts_directory=artifacts_directory,
        video_path=request.config.getoption("--record-video"),
        scheduler_wake_seconds=scheduler_wake_seconds,
    ) as scenario_app:
        yield scenario_app
