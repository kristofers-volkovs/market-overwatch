"""/scrape: start a background ss.lv scrape whose CSV the notifier posts later."""

import discord
from discord import app_commands
from discord.ext import commands

from src.app import (
    InvalidScrapeUrlError,
    ScrapeAlreadyRunningError,
    ScrapeService,
    ScrapeStarted,
)
from src.configs import handle_error
from src.discord_bot.owner import refuse_unless_owner

MAX_PAGES = 20
ALREADY_RUNNING_MESSAGE = (
    "A scrape is already running. Wait for its CSV, then try again."
)
UNEXPECTED_ERROR_MESSAGE = "Something went wrong. See the log."


def format_scrape_started(*, started: ScrapeStarted) -> str:
    minutes = max(1, round(started.estimated_seconds / 60))
    return (
        f"Scrape started: {started.target_url}, {started.pages} page(s),"
        f" about {minutes} min. The CSV will be posted in this channel."
    )


class ScrapeCog(commands.Cog):
    def __init__(self, *, scrape_service: ScrapeService, owner_id: int) -> None:
        self.__scrape_service = scrape_service
        self.__owner_id = owner_id

    @app_commands.command(
        name="scrape", description="Scrape an ss.lv category and post the ads as CSV."
    )
    async def scrape(
        self,
        interaction: discord.Interaction[discord.Client],
        url: str,
        pages: app_commands.Range[int, 1, MAX_PAGES] = 1,
    ) -> None:
        if await refuse_unless_owner(interaction=interaction, owner_id=self.__owner_id):
            return
        try:
            channel_id = interaction.channel_id
            if channel_id is None:
                raise RuntimeError("the /scrape interaction has no channel id")
            started = await self.__scrape_service.start_scrape(
                url=url, pages=pages, channel_id=channel_id
            )
            await interaction.response.send_message(
                format_scrape_started(started=started), ephemeral=True
            )
        except InvalidScrapeUrlError as exc:
            await interaction.response.send_message(
                f"Cannot scrape that URL: {exc.msg}", ephemeral=True
            )
        except ScrapeAlreadyRunningError:
            await interaction.response.send_message(
                ALREADY_RUNNING_MESSAGE, ephemeral=True
            )
        except Exception as exc:
            handle_error(exc)
            await interaction.response.send_message(
                UNEXPECTED_ERROR_MESSAGE, ephemeral=True
            )
