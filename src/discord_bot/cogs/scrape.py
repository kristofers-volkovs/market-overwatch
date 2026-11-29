"""/scrape: start a background ss.lv scrape whose CSV the notifier posts later."""

import discord
from discord import app_commands
from discord.ext import commands

from src.app import (
    MAX_PAGES,
    InvalidScrapeUrlError,
    ScrapeAlreadyRunningError,
    ScrapeService,
    ScrapeStarted,
)
from src.configs import handle_error
from src.discord_bot.formatting import MAX_TARGET_URL_LENGTH, shorten
from src.discord_bot.owner import refuse_unless_owner

ALREADY_RUNNING_MESSAGE = (
    "A scrape is already running. Wait for its CSV, then try again."
)
UNEXPECTED_ERROR_MESSAGE = "Something went wrong. See the log."


def format_scrape_started(*, started: ScrapeStarted) -> str:
    minutes = max(1, round(started.estimated_seconds / 60))
    target_url = shorten(text=started.target_url, limit=MAX_TARGET_URL_LENGTH)
    return (
        f"Scrape started: {target_url}, {started.pages} page(s),"
        f" about {minutes} min. The CSV will be posted in this channel."
    )


def missing_posting_permissions(
    *, interaction: discord.Interaction[discord.Client]
) -> list[str]:
    """Names of the permissions the notifier lacks to post the result in this channel."""
    permissions = interaction.app_permissions
    in_thread = isinstance(interaction.channel, discord.Thread)
    missing: list[str] = []
    if not in_thread and not permissions.send_messages:
        missing.append("Send Messages")
    if in_thread and not permissions.send_messages_in_threads:
        missing.append("Send Messages in Threads")
    if not permissions.attach_files:
        missing.append("Attach Files")
    return missing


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
        # The interaction reply needs no permission; the later channel post does.
        missing_permissions = missing_posting_permissions(interaction=interaction)
        if missing_permissions:
            await interaction.response.send_message(
                "I cannot post the CSV here: missing permission"
                f" {', '.join(missing_permissions)}.",
                ephemeral=True,
            )
            return
        try:
            channel_id = interaction.channel_id
            if channel_id is None:
                raise RuntimeError("the /scrape interaction has no channel id")
            started = await self.__scrape_service.start_scrape(
                url=url, pages=pages, channel_id=channel_id
            )
            await interaction.response.send_message(
                format_scrape_started(started=started),
                ephemeral=True,
                suppress_embeds=True,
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
