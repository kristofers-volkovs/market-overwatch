"""/ping: bot, database and migration health."""

import math

import discord
from discord import app_commands
from discord.ext import commands

from src.app import StatusReport, StatusService


def format_status_report(*, report: StatusReport, latency_seconds: float) -> str:
    database = "reachable" if report.database_ok else "UNREACHABLE"
    revision = report.migration_revision or "unknown"
    latency = (
        f"{latency_seconds * 1000:.0f} ms"
        if math.isfinite(latency_seconds)
        else "unknown"
    )
    return "\n".join(
        [
            "Pong!",
            f"Database: {database}",
            f"Migration revision: {revision}",
            f"Gateway latency: {latency}",
        ]
    )


class StatusCog(commands.Cog):
    def __init__(self, *, status_service: StatusService) -> None:
        self.__status_service = status_service

    @app_commands.command(
        name="ping", description="Check the bot, database and migration state."
    )
    async def ping(self, interaction: discord.Interaction[discord.Client]) -> None:
        report = await self.__status_service.get_status()
        await interaction.response.send_message(
            format_status_report(
                report=report, latency_seconds=interaction.client.latency
            ),
            ephemeral=True,
        )
