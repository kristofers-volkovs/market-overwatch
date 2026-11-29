"""Discord client: intents, cog registration and slash-command sync."""

import logging

import discord
from discord.ext import commands

from src.app import ScrapeService, StatusService
from src.discord_bot.cogs.scrape import ScrapeCog
from src.discord_bot.cogs.status import StatusCog
from src.discord_bot.notifier import ChannelNotifier

logger = logging.getLogger(__name__)


class OverwatchBot(commands.Bot):
    def __init__(
        self,
        *,
        intents: discord.Intents,
        status_service: StatusService,
        scrape_service: ScrapeService,
        scrape_notifier: ChannelNotifier,
        owner_id: int,
        guild_id: int | None,
    ) -> None:
        super().__init__(
            command_prefix=commands.when_mentioned,
            intents=intents,
            help_command=None,
        )
        self.__status_service = status_service
        self.__scrape_service = scrape_service
        self.__owner_id = owner_id
        self.__guild_id = guild_id
        scrape_notifier.bind(client=self)

    async def setup_hook(self) -> None:
        await self.add_cog(StatusCog(status_service=self.__status_service))
        await self.add_cog(
            ScrapeCog(scrape_service=self.__scrape_service, owner_id=self.__owner_id)
        )
        await self.__sync_commands()

    async def on_ready(self) -> None:
        logger.info("Connected to the Discord gateway as %s", self.user)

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
    scrape_notifier: ChannelNotifier,
    owner_id: int,
    guild_id: int | None,
) -> OverwatchBot:
    """Build the bot with minimal intents. Start it with `async with bot: await bot.start(token)`."""
    intents = discord.Intents.none()
    intents.guilds = True
    return OverwatchBot(
        intents=intents,
        status_service=status_service,
        scrape_service=scrape_service,
        scrape_notifier=scrape_notifier,
        owner_id=owner_id,
        guild_id=guild_id,
    )
