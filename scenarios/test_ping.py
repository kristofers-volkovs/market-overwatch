import re

from sqlalchemy import text

from scenarios.harness.app import ScenarioApp
from scenarios.harness.discord.rules import SEND_MESSAGE


async def test_ping(app: ScenarioApp, head_revision: str) -> None:
    """
    1. Boot the application on an empty database.
    2. Invoke /ping.
    """
    async with app.step(
        "1. boot: database migrated, the commands registered for the guild"
    ):
        async with app.session_factory() as session:
            assert (
                await session.scalar(text("SELECT version_num FROM alembic_version"))
                == head_revision
            )
        commands = app.server.commands
        assert [command["name"] for command in commands] == [
            "ping",
            "scrape",
            "overwatch",
            "workers",
            "settings",
        ]
        ping = commands[0]
        assert ping["description"] == "Check the bot, database and migration state."
        assert ping.get("options", []) == []

    async with app.step("2. /ping replies with health"):
        reply = await app.owner.command("ping")
        assert reply.ephemeral is True
        assert await reply.text() == reply.content
        *health, latency = reply.content.split("\n")
        assert health == [
            "Pong!",
            "Database: reachable",
            f"Migration revision: {head_revision}",
        ]
        assert re.fullmatch(r"Gateway latency: \d+ ms", latency)
        assert reply.callback_type == SEND_MESSAGE
