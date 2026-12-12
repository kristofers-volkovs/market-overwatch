"""/scrape: queue a background ss.lv scrape whose CSV the notifier posts later."""

import discord
from discord import app_commands
from discord.ext import commands

from src.app import MAX_PAGES, ScrapeService, ScrapeStarted
from src.discord_bot.filter_view import FilterPrompt
from src.discord_bot.formatting import (
    FILTERS_NOT_APPLIED_MESSAGE,
    FILTERS_NOT_READ_MESSAGE,
    link_without_preview,
    scrape_error_reply,
    search_and_filter_parts,
)
from src.discord_bot.permissions import (
    missing_permissions_reply,
    missing_posting_permissions,
)
from src.products import FilterValue

START_LABEL = "Start"


def format_scrape_started(*, started: ScrapeStarted) -> str:
    parts = [
        link_without_preview(url=started.target_url),
        *search_and_filter_parts(
            search=started.search, filter_lines=started.filter_lines
        ),
    ]
    if started.scans_ahead:
        # The estimate counts from the scan's start, unknown while it waits.
        return (
            f"Scrape queued behind {started.scans_ahead} scan(s):"
            f" {', '.join(parts)}, {started.pages} page(s)."
            " The CSV will be posted in this channel when its turn comes."
        )
    minutes = max(1, round(started.estimated_seconds / 60))
    return (
        f"Scrape started: {', '.join(parts)}, {started.pages} page(s),"
        f" about {minutes} min. The CSV will be posted in this channel."
    )


class ScrapeCog(commands.Cog):
    def __init__(self, *, scrape_service: ScrapeService) -> None:
        self.__scrape_service = scrape_service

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
        missing_permissions = missing_posting_permissions(interaction=interaction)
        if missing_permissions:
            await interaction.response.send_message(
                missing_permissions_reply(missing_permissions=missing_permissions),
                ephemeral=True,
            )
            return
        await interaction.response.defer(ephemeral=True, thinking=True)
        try:
            channel_id = interaction.channel_id
            if channel_id is None:
                raise RuntimeError("the /scrape interaction has no channel id")
            form = await self.__scrape_service.describe_filters(url=url, search=search)
        except Exception as exc:
            await interaction.edit_original_response(
                content=scrape_error_reply(
                    error=exc,
                    url=url,
                    filter_error_reply=FILTERS_NOT_READ_MESSAGE,
                )
            )
            return

        async def start_reply(*, filters: tuple[FilterValue, ...]) -> str:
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
                return scrape_error_reply(
                    error=exc,
                    url=url,
                    filter_error_reply=FILTERS_NOT_APPLIED_MESSAGE,
                )
            return format_scrape_started(started=started)

        if not form.fields:
            await interaction.edit_original_response(
                content=await start_reply(filters=())
            )
            return

        async def start_with_filters(
            *,
            interaction: discord.Interaction[discord.Client],
            filters: tuple[FilterValue, ...],
        ) -> None:
            reply = await start_reply(filters=filters)
            await interaction.response.edit_message(
                content=reply, view=None, suppress_embeds=True
            )

        prompt = FilterPrompt(
            form=form,
            pages=pages,
            confirm_label=START_LABEL,
            on_confirm=start_with_filters,
        )
        await interaction.edit_original_response(content=prompt.render(), view=prompt)
