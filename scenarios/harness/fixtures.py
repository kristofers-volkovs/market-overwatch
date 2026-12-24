"""Scenario fixtures: settings for the scenario database and a booted application.

A pytest plugin, registered by the repository-root `conftest.py` for the scenarios and
the harness tests.
"""

from collections.abc import AsyncIterator

import pytest
from pydantic import SecretStr

from scenarios.harness.app import BootedApp, run_booted_app
from scenarios.harness.ids import (
    GUILD_ID,
    SCENARIO_DATABASE_NAME,
    SCENARIO_TOKEN,
)
from scenarios.harness.legacy.app import ScenarioApp, run_scenario_app
from src.configs import Settings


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


@pytest.fixture
async def legacy_app(scenario_settings: Settings) -> AsyncIterator[ScenarioApp]:
    """The real application behind the old Discord driver, booted fresh for one scenario."""
    async with run_scenario_app(settings=scenario_settings) as scenario_app:
        yield scenario_app
