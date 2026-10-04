"""Discord surface. Never named `discord` (that would shadow discord.py)."""

from src.discord_bot.bot import OverwatchBot, build_bot

__all__ = ["OverwatchBot", "build_bot"]
