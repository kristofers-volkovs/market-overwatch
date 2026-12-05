"""Scenario fixtures: settings for the scenario database and a booted application.

A pytest plugin, registered by the repository-root `conftest.py` for the scenarios and
the harness tests.
"""

from collections.abc import AsyncIterator

import pytest
from pydantic import SecretStr

from scenarios.harness import ScenarioApp, run_scenario_app
from scenarios.harness.ids import (
    GUILD_ID,
    SCENARIO_DATABASE_NAME,
    SCENARIO_TOKEN,
    USER_ID,
)
from src.configs import Settings


@pytest.fixture(scope="session")
def scenario_settings(settings: Settings) -> Settings:
    return settings.model_copy(
        update={
            "POSTGRES_DB": SCENARIO_DATABASE_NAME,
            "DISCORD_BOT_TOKEN": SecretStr(SCENARIO_TOKEN),
            "DISCORD_GUILD_ID": GUILD_ID,
            "DISCORD_OWNER_ID": USER_ID,
        }
    )


@pytest.fixture
async def app(scenario_settings: Settings) -> AsyncIterator[ScenarioApp]:
    """The real application, booted fresh for one scenario."""
    async with run_scenario_app(settings=scenario_settings) as scenario_app:
        yield scenario_app
