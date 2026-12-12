"""Pydantic DTOs returned by services. The only service output other layers see."""

from pydantic import BaseModel, ConfigDict

from src.products import FilterField, FilterValue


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
    # Search words, empty without search.
    search: str = ""
    # One "Label: display" line per applied filter.
    filter_lines: tuple[str, ...] = ()


class TargetScanStats(BaseModel):
    """Outcome of one scan of a stored target; stored as the scan row's stats."""

    model_config = ConfigDict(frozen=True)

    pages_read: int
    # Kept rows plus skipped rows.
    rows_seen: int
    new_products: int
    # Rows of a product already stored, changed or not.
    seen_products: int
    snapshots_written: int
    details_fetched: int
    skipped_rows: dict[str, int]
    # One line per failed list or detail page.
    errors: tuple[str, ...]
    elapsed_seconds: float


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
    # Scans to run before this one, the running one included.
    scans_ahead: int = 0


class FilterForm(BaseModel):
    """The filters a scrape target offers; empty for a search."""

    model_config = ConfigDict(frozen=True)

    target_url: str
    fields: tuple[FilterField, ...]


class ChoiceMatch(BaseModel):
    """Typed text matched against a choice field: the one choice's filter, or labels to suggest.

    `suggestions_are_near_misses` is True when no choice's label contains the text
    and the suggestions are close spellings.
    """

    model_config = ConfigDict(frozen=True)

    filter_value: FilterValue | None
    suggestions: tuple[str, ...]
    suggestions_are_near_misses: bool = False
