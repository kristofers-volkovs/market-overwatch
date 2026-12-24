"""Consumer-owned Protocols for dependencies implemented above `app`."""

from typing import Protocol

from src.app.dto import CsvFile, ScrapeStats


class ScrapeNotifierProtocol(Protocol):
    async def scrape_finished(
        self,
        *,
        channel_id: int,
        stats: ScrapeStats,
        csv_file: CsvFile | None,
        csv_attach_failed: bool = False,
    ) -> None:
        """Post the result; `csv_attach_failed` says an earlier post with the CSV failed."""
        ...

    async def scrape_failed(self, *, channel_id: int) -> None: ...
