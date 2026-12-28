from unittest.mock import MagicMock

import discord

from src.discord_bot import ChannelNotifier, build_bot


async def test_messages_notify_nobody() -> None:
    """Messages repeat words from ads and searches, `@everyone` included."""
    bot = build_bot(
        status_service=MagicMock(),
        scrape_service=MagicMock(),
        overwatch_service=MagicMock(),
        scrape_notifier=ChannelNotifier(),
        guild_id=None,
    )

    assert bot.allowed_mentions is not None
    assert bot.allowed_mentions.to_dict() == discord.AllowedMentions.none().to_dict()
