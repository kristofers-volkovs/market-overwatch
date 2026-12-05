"""Posts scrape results into the channel the scrape was started from."""

import io

import discord

from src.app import CsvFile, ScanStats
from src.discord_bot.formatting import MAX_TARGET_URL_LENGTH, shorten

MAX_ERROR_LINES = 5
MAX_ERROR_LINE_LENGTH = 150
SCRAPE_FAILED_MESSAGE = "The scrape failed unexpectedly. See the log."
CSV_NOT_ATTACHED_LINE = "The CSV could not be attached. See the log."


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
    scope = [shorten(text=stats.target_url, limit=MAX_TARGET_URL_LENGTH)]
    if stats.search:
        scope.append(
            "search " + shorten(text=stats.search, limit=MAX_TARGET_URL_LENGTH)
        )
    if stats.filters:
        scope.append(
            "filters "
            + shorten(text=", ".join(stats.filters), limit=MAX_TARGET_URL_LENGTH)
        )
    lines = [
        f"{opening} {' | '.join(scope)} | pages {stats.pages_read}"
        f" | rows {stats.rows_seen}"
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
        self,
        *,
        channel_id: int,
        stats: ScanStats,
        csv_file: CsvFile | None,
        csv_attach_failed: bool = False,
    ) -> None:
        channel = self.__channel(channel_id=channel_id)
        summary = format_scan_summary(stats=stats)
        if csv_attach_failed:
            summary = f"{summary}\n{CSV_NOT_ATTACHED_LINE}"
        if csv_file is None:
            await channel.send(summary, suppress_embeds=True)
            return
        attachment = discord.File(
            io.BytesIO(csv_file.content), filename=csv_file.filename
        )
        await channel.send(summary, file=attachment, suppress_embeds=True)

    async def scrape_failed(self, *, channel_id: int) -> None:
        await self.__channel(channel_id=channel_id).send(
            SCRAPE_FAILED_MESSAGE, suppress_embeds=True
        )

    def __channel(self, *, channel_id: int) -> discord.PartialMessageable:
        if self.__client is None:
            raise RuntimeError(
                "ChannelNotifier is not bound to a Discord client; call bind() first"
            )
        return self.__client.get_partial_messageable(channel_id)
