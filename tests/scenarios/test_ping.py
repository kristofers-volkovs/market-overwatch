import pytest
from sqlalchemy import text

from tests.scenarios.harness import step
from tests.scenarios.harness.app import ScenarioApp

pytestmark = pytest.mark.scenario


async def test_ping(app: ScenarioApp, head_revision: str) -> None:
    """
    1. Boot the application on an empty database.
    2. Invoke /ping.
    """
    with step("1. boot: database migrated, /ping registered for the guild"):
        async with app.session_factory() as session:
            assert (
                await session.scalar(text("SELECT version_num FROM alembic_version"))
                == head_revision
            )
        commands = app.discord.registered_commands
        assert [command["name"] for command in commands] == ["ping"]
        assert (
            commands[0]["description"] == "Check the bot, database and migration state."
        )
        assert commands[0].get("options", []) == []

    with step("2. /ping replies with health"):
        reply = await app.discord.invoke("ping")
        assert reply.type == 4
        assert reply.ephemeral is True
        assert reply.content == "\n".join(
            [
                "Pong!",
                "Database: reachable",
                f"Migration revision: {head_revision}",
                "Gateway latency: unknown",
            ]
        )
        callbacks = [r for r in app.server.requests if r.path.endswith("/callback")]
        assert len(callbacks) == 1
