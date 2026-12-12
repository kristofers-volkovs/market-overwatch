"""The bot's permissions in the channel a command or button came from."""

import discord


def missing_posting_permissions(
    *, interaction: discord.Interaction[discord.Client]
) -> list[str]:
    """Names of the permissions the bot lacks to post a file in this channel."""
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


def missing_permissions_reply(*, missing_permissions: list[str]) -> str:
    return (
        "I cannot post the CSV here: missing permission"
        f" {', '.join(missing_permissions)}."
    )
