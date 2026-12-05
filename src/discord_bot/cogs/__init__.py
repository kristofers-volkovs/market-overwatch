"""Slash-command cogs. Each receives its services by keyword-only constructor."""

from src.discord_bot.cogs.scrape import ScrapeCog
from src.discord_bot.cogs.status import StatusCog

__all__ = ["ScrapeCog", "StatusCog"]
