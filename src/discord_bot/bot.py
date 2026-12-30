"""Discord client: intents, cog registration and slash-command sync."""

import logging
from typing import Self

import discord
from discord import app_commands
from discord.ext import commands

from src.app import (
    ErrorService,
    OverwatchService,
    ScanReportService,
    ScrapeService,
    SettingsService,
    StatusService,
)
from src.discord_bot.cogs.overwatch import OverwatchCog
from src.discord_bot.cogs.scrape import ScrapeCog
from src.discord_bot.cogs.settings import SettingsCog
from src.discord_bot.cogs.status import StatusCog
from src.discord_bot.cogs.workers import WorkersCog
from src.discord_bot.error_reply import answer_unexpected_error
from src.discord_bot.notifier import ChannelNotifier

logger = logging.getLogger(__name__)


class OverwatchBot(commands.Bot):
    def __init__(
        self,
        *,
        intents: discord.Intents,
        status_service: StatusService,
        scrape_service: ScrapeService,
        overwatch_service: OverwatchService,
        scan_report_service: ScanReportService,
        settings_service: SettingsService,
        error_service: ErrorService,
        scrape_notifier: ChannelNotifier,
        guild_id: int | None,
    ) -> None:
        super().__init__(
            command_prefix=commands.when_mentioned,
            intents=intents,
            help_command=None,
            # Messages repeat words from ads and searches: nobody is to be notified.
            allowed_mentions=discord.AllowedMentions.none(),
        )
        self.__status_service = status_service
        self.__scrape_service = scrape_service
        self.__overwatch_service = overwatch_service
        self.__scan_report_service = scan_report_service
        self.__settings_service = settings_service
        self.__error_service = error_service
        self.__guild_id = guild_id
        self.tree.error(self.__answer_command_error)
        scrape_notifier.bind(client=self)

    async def setup_hook(self) -> None:
        await self.add_cog(StatusCog(status_service=self.__status_service))
        await self.add_cog(
            ScrapeCog(
                scrape_service=self.__scrape_service, error_service=self.__error_service
            )
        )
        await self.add_cog(
            OverwatchCog(
                overwatch_service=self.__overwatch_service,
                error_service=self.__error_service,
            )
        )
        await self.add_cog(
            WorkersCog(
                scan_report_service=self.__scan_report_service,
                error_service=self.__error_service,
            )
        )
        await self.add_cog(
            SettingsCog(
                settings_service=self.__settings_service,
                error_service=self.__error_service,
            )
        )
        await self.__sync_commands()

    async def on_ready(self) -> None:
        logger.info("Connected to the Discord gateway as %s", self.user)

    async def __answer_command_error(
        self,
        interaction: discord.Interaction[Self],
        error: app_commands.AppCommandError,
    ) -> None:
        """What a command raised past its own handling."""
        cause = (
            error.original
            if isinstance(error, app_commands.CommandInvokeError)
            else error
        )
        await answer_unexpected_error(
            interaction=interaction, error=cause, error_service=self.__error_service
        )

    async def __sync_commands(self) -> None:
        if self.__guild_id is None:
            synced = await self.tree.sync()
            logger.info("Synced %d slash commands globally", len(synced))
            return
        guild = discord.Object(id=self.__guild_id)
        self.tree.copy_global_to(guild=guild)
        synced = await self.tree.sync(guild=guild)
        logger.info("Synced %d slash commands to guild %d", len(synced), guild.id)


def build_bot(
    *,
    status_service: StatusService,
    scrape_service: ScrapeService,
    overwatch_service: OverwatchService,
    scan_report_service: ScanReportService,
    settings_service: SettingsService,
    error_service: ErrorService,
    scrape_notifier: ChannelNotifier,
    guild_id: int | None,
) -> OverwatchBot:
    """Build the bot with minimal intents. Start it with `async with bot: await bot.start(token)`."""
    intents = discord.Intents.none()
    intents.guilds = True
    return OverwatchBot(
        intents=intents,
        status_service=status_service,
        scrape_service=scrape_service,
        overwatch_service=overwatch_service,
        scan_report_service=scan_report_service,
        settings_service=settings_service,
        error_service=error_service,
        scrape_notifier=scrape_notifier,
        guild_id=guild_id,
    )
