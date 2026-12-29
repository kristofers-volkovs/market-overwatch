"""Text helpers shared by the messages the bot sends."""

import io
from datetime import datetime

import discord

from src.app import CsvFile

# Discord refuses a longer message.
MAX_MESSAGE_LENGTH = 2000
# Keeps a message naming the target URL under Discord's 2000-character limit.
MAX_TARGET_URL_LENGTH = 300
# Caps the search words, and separately the joined filter lines, for the same limit.
MAX_SEARCH_OR_FILTERS_LENGTH = 300


def shorten(*, text: str, limit: int) -> str:
    """The text cut to at most `limit` characters, ending in an ellipsis when cut."""
    if len(text) <= limit:
        return text
    return text[: limit - 1] + "…"


def as_code(text: str) -> str:
    """The text in one line as code: nothing in it is drawn as a link or other markup."""
    return f"`{' '.join(text.split()).replace('`', "'")}`"


def timestamp_text(moment: datetime) -> str:
    """Date and time, which Discord shows in the reader's own time zone."""
    return f"<t:{int(moment.timestamp())}:f>"


def link_without_preview(*, url: str) -> str:
    """The URL cut short and wrapped in <>, which Discord shows without a preview."""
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


def describe_target(*, url: str, search: str, filter_lines: tuple[str, ...]) -> str:
    """The linked URL, then `search …` and `filters …` when present, comma-joined."""
    return ", ".join(
        [
            link_without_preview(url=url),
            *search_and_filter_parts(search=search, filter_lines=filter_lines),
        ]
    )


def csv_attachment(*, csv_file: CsvFile) -> discord.File:
    return discord.File(io.BytesIO(csv_file.content), filename=csv_file.filename)
