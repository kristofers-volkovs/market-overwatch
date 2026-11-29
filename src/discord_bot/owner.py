"""The owner check for commands only the configured owner may use."""

import discord

NOT_OWNER_MESSAGE = "This bot answers only its owner."


async def refuse_unless_owner(
    *, interaction: discord.Interaction[discord.Client], owner_id: int
) -> bool:
    """True when refused; the ephemeral refusal has then already been sent."""
    if interaction.user.id == owner_id:
        return False
    await interaction.response.send_message(NOT_OWNER_MESSAGE, ephemeral=True)
    return True
