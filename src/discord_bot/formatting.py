"""Text helpers shared by the messages the bot sends."""

# Keeps a message naming the target URL under Discord's 2000-character limit.
MAX_TARGET_URL_LENGTH = 300
# Caps the search words, and separately the joined filter lines, for the same limit.
MAX_SEARCH_OR_FILTERS_LENGTH = 300


def shorten(*, text: str, limit: int) -> str:
    """The text cut to at most `limit` characters, ending in an ellipsis when cut."""
    if len(text) <= limit:
        return text
    return text[: limit - 1] + "…"


def link_without_preview(*, url: str) -> str:
    """The URL cut to MAX_TARGET_URL_LENGTH and wrapped in <>, which Discord shows without a preview."""
    return f"<{shorten(text=url, limit=MAX_TARGET_URL_LENGTH)}>"


def search_and_filter_parts(*, search: str, filter_lines: tuple[str, ...]) -> list[str]:
    """`search …` and `filters …`, each only when present and each cut short."""
    parts: list[str] = []
    if search:
        parts.append(
            "search " + shorten(text=search, limit=MAX_SEARCH_OR_FILTERS_LENGTH)
        )
    if filter_lines:
        joined_filters = ", ".join(filter_lines)
        parts.append(
            "filters "
            + shorten(text=joined_filters, limit=MAX_SEARCH_OR_FILTERS_LENGTH)
        )
    return parts
