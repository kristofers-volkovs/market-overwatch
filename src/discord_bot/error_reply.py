"""What the owner is told of an error, which is saved when it is not theirs."""

import discord

from src.app import (
    DuplicateTargetError,
    ErrorService,
    FilterFormError,
    InvalidScrapeTargetError,
)
from src.discord_bot.formatting import MAX_MESSAGE_LENGTH, shorten

FILTERS_NOT_READ_MESSAGE = "Could not read the filters for that category. See the log."
FILTERS_NOT_APPLIED_MESSAGE = "Could not apply those filters. See the log."
DUPLICATE_TARGET_MESSAGE = "That target is already watched."
UNEXPECTED_ERROR_MESSAGE = "Something went wrong. See the log."


async def send_ephemeral_reply(
    *, interaction: discord.Interaction[discord.Client], text: str
) -> None:
    """As a follow-up when the interaction is answered already."""
    if interaction.response.is_done():
        await interaction.followup.send(text, ephemeral=True)
    else:
        await interaction.response.send_message(text, ephemeral=True)


async def answer_unexpected_error(
    *,
    interaction: discord.Interaction[discord.Client],
    error: Exception,
    error_service: ErrorService,
) -> None:
    try:
        # First, as Discord waits three seconds and the database may be what broke.
        await send_ephemeral_reply(
            interaction=interaction, text=UNEXPECTED_ERROR_MESSAGE
        )
    finally:
        await error_service.save(error=error)


async def target_error_reply(
    *,
    error: Exception,
    url: str | None,
    filter_error_reply: str,
    error_service: ErrorService,
) -> str:
    """The owner's reply for an error from /scrape or /overwatch add; filter and unknown errors are saved.

    `filter_error_reply` answers a `FilterFormError`: reading the form or applying the filters.
    """
    if isinstance(error, DuplicateTargetError):
        return DUPLICATE_TARGET_MESSAGE
    if isinstance(error, InvalidScrapeTargetError):
        # With no URL given the reason is about the options, not a URL.
        subject = "that URL" if url is not None else "that"
        return shorten(
            text=f"Cannot scrape {subject}: {error.msg}", limit=MAX_MESSAGE_LENGTH
        )
    await error_service.save(error=error)
    if isinstance(error, FilterFormError):
        return filter_error_reply
    return UNEXPECTED_ERROR_MESSAGE
