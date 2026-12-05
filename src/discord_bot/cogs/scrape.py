"""/scrape: start a background ss.lv scrape whose CSV the notifier posts later."""

import discord
from discord import app_commands
from discord.ext import commands

from src.app import (
    MAX_PAGES,
    FilterFormError,
    InvalidScrapeUrlError,
    ScrapeAlreadyRunningError,
    ScrapeService,
    ScrapeStarted,
)
from src.configs import handle_error
from src.discord_bot.filter_view import FilterPrompt
from src.discord_bot.formatting import (
    MAX_TARGET_URL_LENGTH,
    link_without_preview,
    shorten,
)
from src.products import FilterValue

ALREADY_RUNNING_MESSAGE = (
    "A scrape is already running. Wait for its CSV, then try again."
)
FILTER_FORM_FAILED_MESSAGE = (
    "Could not read the filters for that category. See the log."
)
UNEXPECTED_ERROR_MESSAGE = "Something went wrong. See the log."
START_LABEL = "Start"


def format_scrape_started(*, started: ScrapeStarted) -> str:
    minutes = max(1, round(started.estimated_seconds / 60))
    parts = [link_without_preview(url=started.target_url)]
    if started.search:
        parts.append(
            "search " + shorten(text=started.search, limit=MAX_TARGET_URL_LENGTH)
        )
    if started.filters:
        parts.append(
            "filters "
            + shorten(text=", ".join(started.filters), limit=MAX_TARGET_URL_LENGTH)
        )
    return (
        f"Scrape started: {', '.join(parts)}, {started.pages} page(s),"
        f" about {minutes} min. The CSV will be posted in this channel."
    )


def scrape_error_reply(*, error: Exception, url: str | None) -> str:
    """The owner's reply for an error from the scrape service; unknown ones are logged."""
    if isinstance(error, InvalidScrapeUrlError):
        # With no URL given the reason is about the options, not a URL.
        subject = "that URL" if url is not None else "that"
        return f"Cannot scrape {subject}: {error.msg}"
    if isinstance(error, ScrapeAlreadyRunningError):
        return ALREADY_RUNNING_MESSAGE
    if isinstance(error, FilterFormError):
        return FILTER_FORM_FAILED_MESSAGE
    handle_error(error)
    return UNEXPECTED_ERROR_MESSAGE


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
                "I cannot post the CSV here: missing permission"
                f" {', '.join(missing_permissions)}.",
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
                content=scrape_error_reply(error=exc, url=url)
            )
            return
        if not form.fields:
            reply = await self.__start(
                url=url, search=search, pages=pages, channel_id=channel_id, filters=()
            )
            await interaction.edit_original_response(content=reply)
            return

        async def start_with_filters(
            confirm_interaction: discord.Interaction[discord.Client],
            filters: tuple[FilterValue, ...],
        ) -> None:
            reply = await self.__start(
                url=url,
                search=search,
                pages=pages,
                channel_id=channel_id,
                filters=filters,
            )
            await confirm_interaction.response.edit_message(
                content=reply, view=None, suppress_embeds=True
            )

        prompt = FilterPrompt(
            form=form,
            pages=pages,
            confirm_label=START_LABEL,
            on_confirm=start_with_filters,
        )
        await interaction.edit_original_response(content=prompt.render(), view=prompt)

    async def __start(
        self,
        *,
        url: str | None,
        search: str | None,
        pages: int,
        channel_id: int,
        filters: tuple[FilterValue, ...],
    ) -> str:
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
            return scrape_error_reply(error=exc, url=url)
        return format_scrape_started(started=started)
