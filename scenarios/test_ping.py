import re

from sqlalchemy import text

from scenarios.harness.app import ScenarioApp
from scenarios.harness.discord.server import SEND_MESSAGE


async def test_ping(app: ScenarioApp, head_revision: str) -> None:
    """
    1. Boot the application on an empty database.
    2. Invoke /ping.
    """
    async with app.step(
        "1. boot: database migrated, /ping, /scrape and /overwatch registered for the guild"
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
        ]
        ping, scrape, _ = commands
        assert ping["description"] == "Check the bot, database and migration state."
        assert ping.get("options", []) == []
        assert scrape["description"] == (
            "Scrape an ss.lv category or search and post the ads as CSV."
        )
        assert [
            (
                option["name"],
                option["required"],
                option.get("min_value"),
                option.get("max_value"),
            )
            for option in scrape["options"]
        ] == [
            ("url", False, None, None),
            ("search", False, None, None),
            ("pages", False, 1, 20),
        ]

    async with app.step("2. /ping replies with health"):
        reply = await app.discord.command("ping")
        assert reply.ephemeral is True
        assert await reply.text() == reply.content
        *health, latency = reply.content.split("\n")
        assert health == [
            "Pong!",
            "Database: reachable",
            f"Migration revision: {head_revision}",
        ]
        assert re.fullmatch(r"Gateway latency: \d+ ms", latency)
        callbacks = [r for r in app.server.requests if r.path.endswith("/callback")]
        assert [callback.body["type"] for callback in callbacks] == [SEND_MESSAGE]
