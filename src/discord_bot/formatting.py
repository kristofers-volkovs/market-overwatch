"""Text helpers shared by the messages the bot sends."""

# Keeps a message naming the target URL under Discord's 2000-character limit.
MAX_TARGET_URL_LENGTH = 300


def shorten(*, text: str, limit: int) -> str:
    """The text cut to at most `limit` characters, ending in an ellipsis when cut."""
    if len(text) <= limit:
        return text
    return text[: limit - 1] + "…"


def link_without_preview(*, url: str) -> str:
    """The URL cut to MAX_TARGET_URL_LENGTH and wrapped in <>, which Discord shows without a preview."""
    return f"<{shorten(text=url, limit=MAX_TARGET_URL_LENGTH)}>"
