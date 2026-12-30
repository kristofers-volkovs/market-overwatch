"""/settings: see and change what the owner may set."""

import discord
from discord import app_commands
from discord.ext import commands

from src.app import ErrorService, SettingsService
from src.discord_bot.settings_view import SettingsView


class SettingsCog(commands.Cog):
    def __init__(
        self, *, settings_service: SettingsService, error_service: ErrorService
    ) -> None:
        self.__settings_service = settings_service
        self.__error_service = error_service

    @app_commands.command(
        name="settings", description="See and change how often the targets are scanned."
    )
    async def show_settings(
        self, interaction: discord.Interaction[discord.Client]
    ) -> None:
        await interaction.response.send_message(
            view=SettingsView(
                settings_service=self.__settings_service,
                error_service=self.__error_service,
            ),
            ephemeral=True,
        )
