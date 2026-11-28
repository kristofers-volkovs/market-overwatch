"""Scenario fixtures: settings for the scenario database and a booted application."""

from collections.abc import AsyncIterator

import pytest
from pydantic import SecretStr

from src.configs import Settings
from tests.scenarios.harness.app import ScenarioApp, run_scenario_app
from tests.scenarios.harness.ids import GUILD_ID, SCENARIO_DATABASE_NAME, SCENARIO_TOKEN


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
async def app(scenario_settings: Settings) -> AsyncIterator[ScenarioApp]:
    """The real application, booted fresh for one scenario."""
    async with run_scenario_app(settings=scenario_settings) as scenario_app:
        yield scenario_app
