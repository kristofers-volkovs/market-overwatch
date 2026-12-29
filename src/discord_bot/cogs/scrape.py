"""/scrape: queue a background ss.lv scrape whose CSV the notifier posts later."""

import discord
from discord import app_commands
from discord.ext import commands

from src.app import MAX_PAGES, ErrorService, ScrapeService, ScrapeStarted
from src.discord_bot.error_reply import (
    FILTERS_NOT_APPLIED_MESSAGE,
    FILTERS_NOT_READ_MESSAGE,
    target_error_reply,
)
from src.discord_bot.filter_view import submit_or_prompt_for_filters
from src.discord_bot.formatting import describe_target
from src.discord_bot.permissions import missing_posting_permissions_reply
from src.products import FilterValue

START_LABEL = "Start"
ALREADY_STARTED_MESSAGE = "Already started."


def format_scrape_started(*, started: ScrapeStarted) -> str:
    target_description = describe_target(
        url=started.target_url,
        search=started.search,
        filter_lines=started.filter_lines,
    )
    if started.scans_ahead:
        # The estimate counts from the scan's start, unknown while it waits.
        return (
            f"Scrape queued behind {started.scans_ahead} scan(s):"
            f" {target_description}, {started.pages} page(s)."
            " The CSV will be posted in this channel when its turn comes."
        )
    minutes = max(1, round(started.estimated_seconds / 60))
    # They take turns at the one request ss.lv gets every few seconds.
    other_scans_note = (
        f", longer while {started.other_scans_running} other scan(s) run"
        if started.other_scans_running
        else ""
    )
    return (
        f"Scrape started: {target_description}, {started.pages} page(s),"
        f" about {minutes} min{other_scans_note}. The CSV will be posted in this channel."
    )


class ScrapeCog(commands.Cog):
    def __init__(
        self, *, scrape_service: ScrapeService, error_service: ErrorService
    ) -> None:
        self.__scrape_service = scrape_service
        self.__error_service = error_service

    @app_commands.command(
        name="scrape",
        description="Scrape an ss.lv category or search and post the ads as CSV.",
    )
    async def scrape(
        self,
        interaction: discord.Interaction[discord.Client],
        url: str | None = None,
        search: str | None = None,
        pages: app_commands.Range[int, 1, MAX_PAGES] = 1,
    ) -> None:
        # The interaction reply needs no permission; the later channel post does.
        refusal = missing_posting_permissions_reply(interaction=interaction)
        if refusal is not None:
            await interaction.response.send_message(refusal, ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            channel_id = interaction.channel_id
            if channel_id is None:
                raise RuntimeError("the /scrape interaction has no channel id")
            form = await self.__scrape_service.read_filter_form(url=url, search=search)
        except Exception as exc:
            await interaction.edit_original_response(
                content=await target_error_reply(
                    error=exc,
                    url=url,
                    filter_error_reply=FILTERS_NOT_READ_MESSAGE,
                    error_service=self.__error_service,
                )
            )
            return

        async def start_scrape_with_filters(*, filters: tuple[FilterValue, ...]) -> str:
            """Start the scrape; the started text, or the reply for why it did not start."""
            try:
                started = await self.__scrape_service.start_scrape(
                    url=url,
                    search=search,
                    pages=pages,
                    channel_id=channel_id,
                    filters=filters,
                )
            except Exception as exc:
                return await target_error_reply(
                    error=exc,
                    url=url,
                    filter_error_reply=FILTERS_NOT_APPLIED_MESSAGE,
                    error_service=self.__error_service,
                )
            return format_scrape_started(started=started)

        await submit_or_prompt_for_filters(
            interaction=interaction,
            form=form,
            confirm_label=START_LABEL,
            submit_filters=start_scrape_with_filters,
            already_confirmed_reply=ALREADY_STARTED_MESSAGE,
            error_service=self.__error_service,
            pages=pages,
        )
