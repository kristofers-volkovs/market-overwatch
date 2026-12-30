"""Pydantic DTOs returned by services. The only service output other layers see."""

from typing import Self
from uuid import UUID

from pydantic import AwareDatetime, BaseModel, ConfigDict

from src.app.setting_declarations import SettingKey
from src.db import ScanKind, ScanStatus
from src.products import FilterField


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


class ScrapeStats(BaseModel):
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
    # Search words, empty without search.
    search: str = ""
    # One "Label: display" line per applied filter.
    filter_lines: tuple[str, ...] = ()


class ScanCounts(BaseModel):
    """What a scan has read and written so far."""

    model_config = ConfigDict(frozen=True)

    pages_read: int = 0
    # Pages it will read, known once page 1 is read.
    page_count: int = 0
    # Kept rows plus skipped rows.
    rows_seen: int = 0
    new_products: int = 0
    # Rows of a product already stored, changed or not.
    seen_products: int = 0
    snapshots_written: int = 0
    details_fetched: int = 0
    skipped_rows: dict[str, int] = {}

    def plus(
        self,
        *,
        new_products: int = 0,
        seen_products: int = 0,
        snapshots_written: int = 0,
        details_fetched: int = 0,
    ) -> Self:
        return self.model_copy(
            update={
                "new_products": self.new_products + new_products,
                "seen_products": self.seen_products + seen_products,
                "snapshots_written": self.snapshots_written + snapshots_written,
                "details_fetched": self.details_fetched + details_fetched,
            }
        )


class ScanStats(ScanCounts):
    """How far a scan is; stored as the scan row's stats.

    Rows written before chunk 5 have some fields less, and their error texts here.
    """

    # What it is doing: `fetching details 12/85`; empty once it has ended.
    activity: str = ""
    # Errors saved under the scan's id.
    error_count: int = 0
    elapsed_seconds: float = 0.0


class ScrapeStarted(BaseModel):
    """Acknowledgement of a scrape queued to run in the background."""

    model_config = ConfigDict(frozen=True)

    target_url: str
    # After the page cap.
    pages: int
    estimated_seconds: float
    # Search words, empty without search.
    search: str = ""
    # One "Label: display" line per applied filter.
    filter_lines: tuple[str, ...] = ()
    # Scans asked for before this one that have not ended, when it has to wait for some of
    # them; 0 when it starts at once.
    scans_ahead: int = 0
    # Scans under way beside it, which share the request spacing with it.
    other_scans_running: int = 0


class FilterForm(BaseModel):
    """The filters a scrape target offers; empty for a search."""

    model_config = ConfigDict(frozen=True)

    target_url: str
    fields: tuple[FilterField, ...]


class OverwatchTargetAdded(BaseModel):
    """A target stored, its first scan queued unless that failed."""

    model_config = ConfigDict(frozen=True)

    target_id: int
    target_url: str
    # Search words, empty without search.
    search: str
    # One "Label: display" line per filter.
    filter_lines: tuple[str, ...]
    scan_queued: bool


class DescribedTarget(BaseModel):
    """What is scanned, as a message names it."""

    model_config = ConfigDict(frozen=True)

    # `Video card`, or `Homes / riga region` from the path below the top category when it
    # has no product class of its own;
    # empty for a search of the whole site.
    category_name: str
    category_path: str
    target_url: str
    search: str
    # One "Label: display" line per filter.
    filter_lines: tuple[str, ...]


class OverwatchTargetSummary(DescribedTarget):
    """One watched target as the list shows it."""

    target_id: int
    # Latest end of a scan that was not interrupted, whatever its status.
    last_scan_at: AwareDatetime | None
    # Distinct products read by any scan of the target.
    product_count: int


class OverwatchTargetPage(BaseModel):
    """One page of the watched targets."""

    model_config = ConfigDict(frozen=True)

    targets: tuple[OverwatchTargetSummary, ...]
    # From 1; 1 when there are no targets.
    page_number: int
    # 0 when there are no targets.
    page_count: int


class TargetCsv(BaseModel):
    """A target's stored products as a CSV; no file when no row is left."""

    model_config = ConfigDict(frozen=True)

    csv_file: CsvFile | None
    product_count: int
    # Products that could not be typed, logged.
    products_left_out: int


class ScanSummary(BaseModel):
    """One scan, waiting, running or ended."""

    model_config = ConfigDict(frozen=True)

    scan_id: int
    target: DescribedTarget
    kind: ScanKind
    status: ScanStatus
    stats: ScanStats
    # None until it has ended; for an interrupted scan, when that was noticed.
    finished_at: AwareDatetime | None


class ScanPage(BaseModel):
    model_config = ConfigDict(frozen=True)

    scans: tuple[ScanSummary, ...]
    # From 1; 1 when there are no scans.
    page_number: int
    # 0 when there are no scans.
    page_count: int


class SettingSummary(BaseModel):
    """One setting as the owner reads and types it."""

    model_config = ConfigDict(frozen=True)

    key: SettingKey
    name: str
    value: str
    default: str
    # What may be typed as its value.
    input_hint: str


class ErrorSummary(BaseModel):
    """A saved error without its trace."""

    model_config = ConfigDict(frozen=True)

    error_id: UUID
    error_type: str
    message: str


class ErrorPage(BaseModel):
    """One page of a scan's errors."""

    model_config = ConfigDict(frozen=True)

    scan_id: int
    errors: tuple[ErrorSummary, ...]
    # From 1; 1 when there are no errors.
    page_number: int
    # 0 when there are no errors.
    page_count: int


class ErrorDetails(ErrorSummary):
    # The chain with its context, then every traceback.
    stack_trace: str
    created_at: AwareDatetime
