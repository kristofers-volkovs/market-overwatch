"""Commands the bot does not have, for the tests of the harness itself."""

from collections.abc import Awaitable, Callable
from typing import Any

import discord
from discord import app_commands
from discord.ext import commands

from scenarios.harness.ids import GUILD_ID

type BotInteraction = discord.Interaction[discord.Client]
type Act = Callable[[BotInteraction], Awaitable[Any]]


class ActCog(commands.Cog):
    """An /act command that does what the test tells it to; one per booted app."""

    def __init__(self, *, act: Act) -> None:
        self.__act = act

    @app_commands.command(name="act", description="Throwaway.")
    async def act(self, interaction: BotInteraction) -> None:
        await self.__act(interaction)


async def sync_cog(*, bot: commands.Bot, cog: commands.Cog) -> None:
    """Give the bot the cog's commands, and the fake Discord too."""
    await bot.add_cog(cog)
    guild = discord.Object(id=GUILD_ID)
    bot.tree.copy_global_to(guild=guild)
    await bot.tree.sync(guild=guild)
