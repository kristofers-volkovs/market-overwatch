"""Slash-command cogs. Each receives its services by keyword-only constructor."""

from src.discord_bot.cogs.overwatch import OverwatchCog
from src.discord_bot.cogs.scrape import ScrapeCog
from src.discord_bot.cogs.settings import SettingsCog
from src.discord_bot.cogs.status import StatusCog
from src.discord_bot.cogs.workers import WorkersCog

__all__ = ["OverwatchCog", "ScrapeCog", "SettingsCog", "StatusCog", "WorkersCog"]
