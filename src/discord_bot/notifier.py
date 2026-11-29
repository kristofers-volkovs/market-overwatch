"""Posts scrape results into the channel the scrape was started from."""

import io

import discord

from src.app import CsvFile, ScanStats

MAX_ERROR_LINES = 5
MAX_ERROR_LINE_LENGTH = 150
# Keeps the whole summary under Discord's 2000-character limit; see format_scan_summary.
MAX_TARGET_URL_LENGTH = 300
SCRAPE_FAILED_MESSAGE = "The scrape failed unexpectedly. See the log."


def shorten(*, text: str, limit: int) -> str:
    """The text cut to at most `limit` characters, ending in an ellipsis when cut."""
    if len(text) <= limit:
        return text
    return text[: limit - 1] + "…"


def format_scan_summary(*, stats: ScanStats) -> str:
    """One stats line plus a few capped error lines, well under 2000 characters."""
    opening = (
        "Scrape stopped early (a list page failed):"
        if stats.partial
        else "Scrape finished:"
    )
    skipped_total = sum(stats.skipped_rows.values())
    skipped = f"skipped {skipped_total}"
    if stats.skipped_rows:
        reasons = ", ".join(
            f"{reason} {count}" for reason, count in stats.skipped_rows.items()
        )
        skipped = f"{skipped} ({reasons})"
    target_url = shorten(text=stats.target_url, limit=MAX_TARGET_URL_LENGTH)
    lines = [
        f"{opening} {target_url} | pages {stats.pages_read} | rows {stats.rows_seen}"
        f" | products {stats.products_fetched} | {skipped}"
        f" | errors {len(stats.errors)} | {stats.elapsed_seconds:.0f} s"
    ]
    lines.extend(
        f"- {shorten(text=message, limit=MAX_ERROR_LINE_LENGTH)}"
        for message in stats.errors[:MAX_ERROR_LINES]
    )
    hidden_error_count = len(stats.errors) - MAX_ERROR_LINES
    if hidden_error_count > 0:
        lines.append(f"- and {hidden_error_count} more")
    return "\n".join(lines)


class ChannelNotifier:
    """ScrapeNotifierProtocol over a Discord client; bound to the bot before use."""

    def __init__(self) -> None:
        self.__client: discord.Client | None = None

    def bind(self, *, client: discord.Client) -> None:
        self.__client = client

    async def scrape_finished(
        self, *, channel_id: int, stats: ScanStats, csv_file: CsvFile | None
    ) -> None:
        channel = self.__channel(channel_id=channel_id)
        summary = format_scan_summary(stats=stats)
        if csv_file is None:
            await channel.send(summary)
            return
        attachment = discord.File(
            io.BytesIO(csv_file.content), filename=csv_file.filename
        )
        await channel.send(summary, file=attachment)

    async def scrape_failed(self, *, channel_id: int) -> None:
        await self.__channel(channel_id=channel_id).send(SCRAPE_FAILED_MESSAGE)

    def __channel(self, *, channel_id: int) -> discord.PartialMessageable:
        if self.__client is None:
            raise RuntimeError(
                "ChannelNotifier is not bound to a Discord client; call bind() first"
            )
        return self.__client.get_partial_messageable(channel_id)
