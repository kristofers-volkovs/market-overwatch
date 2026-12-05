"""Text helpers shared by the messages the bot sends."""

# Keeps a message naming the target URL under Discord's 2000-character limit.
MAX_TARGET_URL_LENGTH = 300


def shorten(*, text: str, limit: int) -> str:
    """The text cut to at most `limit` characters, ending in an ellipsis when cut."""
    if len(text) <= limit:
        return text
    return text[: limit - 1] + "…"
