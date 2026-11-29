"""Consumer-owned Protocols for dependencies implemented above `app`."""

from typing import Protocol

from src.app.dto import CsvFile, ScanStats


class ScrapeNotifierProtocol(Protocol):
    async def scrape_finished(
        self, *, channel_id: int, stats: ScanStats, csv_file: CsvFile | None
    ) -> None: ...

    async def scrape_failed(self, *, channel_id: int) -> None: ...
