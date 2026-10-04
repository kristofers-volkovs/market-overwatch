"""Discord client: intents, cog registration and slash-command sync."""

import logging

import discord
from discord.ext import commands

from src.app import StatusService
from src.discord_bot.cogs.status import StatusCog

logger = logging.getLogger(__name__)


class OverwatchBot(commands.Bot):
    def __init__(
        self,
        *,
        intents: discord.Intents,
        status_service: StatusService,
        guild_id: int | None,
    ) -> None:
        super().__init__(
            command_prefix=commands.when_mentioned,
            intents=intents,
            help_command=None,
        )
        self.__status_service = status_service
        self.__guild_id = guild_id

    async def setup_hook(self) -> None:
        await self.add_cog(StatusCog(status_service=self.__status_service))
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


def build_bot(*, status_service: StatusService, guild_id: int | None) -> OverwatchBot:
    """Build the bot with minimal intents. Start it with `async with bot: await bot.start(token)`."""
    intents = discord.Intents.none()
    intents.guilds = True
    return OverwatchBot(
        intents=intents, status_service=status_service, guild_id=guild_id
    )
