"""Text helpers shared by the messages the bot sends."""

from src.app import FilterFormError, InvalidScrapeTargetError
from src.configs import handle_error

FILTERS_NOT_READ_MESSAGE = "Could not read the filters for that category. See the log."
FILTERS_NOT_APPLIED_MESSAGE = "Could not apply those filters. See the log."
UNEXPECTED_ERROR_MESSAGE = "Something went wrong. See the log."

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


def target_parts(*, url: str, search: str, filter_lines: tuple[str, ...]) -> str:
    """The linked URL, then `search …` and `filters …` when present, comma-joined."""
    return ", ".join(
        [
            link_without_preview(url=url),
            *search_and_filter_parts(search=search, filter_lines=filter_lines),
        ]
    )


def scrape_error_reply(
    *, error: Exception, url: str | None, filter_error_reply: str
) -> str:
    """The owner's reply for an error from the scrape service; filter and unknown errors are logged.

    `filter_error_reply` is the reply for a `FilterFormError`, which depends on
    the step that failed: reading the form or applying the picked filters.
    """
    if isinstance(error, InvalidScrapeTargetError):
        # With no URL given the reason is about the options, not a URL.
        subject = "that URL" if url is not None else "that"
        return f"Cannot scrape {subject}: {error.msg}"
    if isinstance(error, FilterFormError):
        handle_error(error)
        return filter_error_reply
    handle_error(error)
    return UNEXPECTED_ERROR_MESSAGE
