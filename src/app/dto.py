"""Pydantic DTOs returned by services. The only service output other layers see."""

from pydantic import BaseModel, ConfigDict


class StatusReport(BaseModel):
    """Health snapshot for /ping."""

    model_config = ConfigDict(frozen=True)

    database_ok: bool
    migration_revision: str | None


class CsvFile(BaseModel):
    """A ready-to-send CSV attachment, gzipped when large."""

    model_config = ConfigDict(frozen=True)

    filename: str
    content: bytes


class ScanStats(BaseModel):
    """Outcome of one finished scrape."""

    model_config = ConfigDict(frozen=True)

    target_url: str
    pages_read: int
    # Kept rows plus skipped rows.
    rows_seen: int
    products_fetched: int
    skipped_rows: dict[str, int]
    # One line per failed list or detail page.
    errors: tuple[str, ...]
    elapsed_seconds: float
    # A list page failed, so later pages were not read.
    partial: bool


class ScrapeStarted(BaseModel):
    """Acknowledgement of a scrape started in the background."""

    model_config = ConfigDict(frozen=True)

    target_url: str
    # After the page cap.
    pages: int
    estimated_seconds: float
