"""/workers running and history: what the scans are doing, and how the ended ones went."""

import discord
from discord import app_commands
from discord.ext import commands

from src.app import ErrorService, ScanReportService
from src.discord_bot.scan_view import ScanListing, ScanListView


class WorkersCog(commands.Cog):
    workers = app_commands.Group(
        name="workers", description="See the scans: what they do, found and met."
    )

    def __init__(
        self, *, scan_report_service: ScanReportService, error_service: ErrorService
    ) -> None:
        self.__error_service = error_service
        self.__running = ScanListing(
            heading="## Running scans",
            empty_message="No scan is running or waiting.",
            load_page=scan_report_service.list_unended,
            has_refresh=True,
        )
        self.__history = ScanListing(
            heading="## Finished scans",
            empty_message="No scan has finished yet.",
            load_page=scan_report_service.list_ended,
            has_refresh=False,
        )

    @workers.command(name="running", description="See the running and waiting scans.")
    async def show_running(
        self, interaction: discord.Interaction[discord.Client]
    ) -> None:
        await self.__send_list(interaction=interaction, listing=self.__running)

    @workers.command(
        name="history", description="See the finished scans, newest first."
    )
    async def show_history(
        self, interaction: discord.Interaction[discord.Client]
    ) -> None:
        await self.__send_list(interaction=interaction, listing=self.__history)

    async def __send_list(
        self,
        *,
        interaction: discord.Interaction[discord.Client],
        listing: ScanListing,
    ) -> None:
        page = await listing.load_page(page_number=1)
        if not page.scans:
            await interaction.response.send_message(
                listing.empty_message, ephemeral=True
            )
            return
        await interaction.response.send_message(
            view=ScanListView(
                listing=listing, page=page, error_service=self.__error_service
            ),
            ephemeral=True,
        )
