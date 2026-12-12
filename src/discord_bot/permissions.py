"""The bot's permissions in the channel a command or button came from."""

import discord


def missing_posting_permissions_reply(
    *, interaction: discord.Interaction[discord.Client]
) -> str | None:
    """The refusal naming the permissions the bot lacks to post a file here; None when it has them."""
    permissions = interaction.app_permissions
    in_thread = isinstance(interaction.channel, discord.Thread)
    missing: list[str] = []
    if not in_thread and not permissions.send_messages:
        missing.append("Send Messages")
    if in_thread and not permissions.send_messages_in_threads:
        missing.append("Send Messages in Threads")
    if not permissions.attach_files:
        missing.append("Attach Files")
    if not missing:
        return None
    return f"I cannot post the CSV here: missing permission {', '.join(missing)}."
