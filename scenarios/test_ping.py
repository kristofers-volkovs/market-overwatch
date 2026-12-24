from sqlalchemy import text

from scenarios.harness.legacy.app import ScenarioApp
from scenarios.harness.legacy.steps import step


async def test_ping(legacy_app: ScenarioApp, head_revision: str) -> None:
    """
    1. Boot the application on an empty database.
    2. Invoke /ping.
    """
    with step(
        "1. boot: database migrated, /ping, /scrape and /overwatch registered for the guild"
    ):
        async with legacy_app.session_factory() as session:
            assert (
                await session.scalar(text("SELECT version_num FROM alembic_version"))
                == head_revision
            )
        commands = legacy_app.discord.registered_commands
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

    with step("2. /ping replies with health"):
        reply = await legacy_app.discord.invoke("ping")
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
        callbacks = [
            r for r in legacy_app.server.requests if r.path.endswith("/callback")
        ]
        assert len(callbacks) == 1
