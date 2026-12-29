"""Answers an error nobody expected: saved, and told to the owner without internals."""

import discord

from src.app import ErrorService

UNEXPECTED_ERROR_MESSAGE = "Something went wrong. See the log."


async def answer(
    *, interaction: discord.Interaction[discord.Client], text: str
) -> None:
    """An ephemeral message, a follow-up when the interaction is answered already."""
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
    await error_service.save(error=error)
    await answer(interaction=interaction, text=UNEXPECTED_ERROR_MESSAGE)
