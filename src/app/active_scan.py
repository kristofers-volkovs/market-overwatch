"""A scan from the moment it is asked for until it ends: what it is and how far it is."""

from collections.abc import Awaitable, Callable
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime
from uuid import UUID

from src.app.dto import ScanCounts, ScanStats
from src.db import ScanKind, ScanStatus
from src.scrapers.protocols import ScanTarget

type ScanWork = Callable[[ActiveScan], Awaitable[ScanStatus | None]]

# The scan whose worker is running this code; None outside any.
current_scan_id: ContextVar[int | None] = ContextVar("current_scan_id", default=None)


@dataclass(frozen=True, slots=True, kw_only=True)
class ScanRequest:
    target: ScanTarget
    # None for a /scrape.
    target_id: int | None
    kind: ScanKind
    page_limit: int
    # Does the scan and gives its final status; None when there was nothing to scan any
    # more. What it raises ends the scan as failed.
    work: ScanWork


@dataclass(slots=True, kw_only=True, eq=False)
class ActiveScan:
    scan_id: int
    request: ScanRequest
    monotonic: Callable[[], float]
    activity: str = "queued"
    counts: ScanCounts = field(default_factory=ScanCounts)
    error_ids: list[UUID] = field(default_factory=list)
    # None while it waits.
    started_at: datetime | None = None
    # The same moment on the monotonic clock.
    started_at_seconds: float = 0.0

    def start(self, *, now: datetime) -> None:
        self.started_at = now
        self.started_at_seconds = self.monotonic()

    def stats(self) -> ScanStats:
        return self.stats_with(self.counts)

    def stats_with(self, counts: ScanCounts) -> ScanStats:
        """These counts, with the activity, errors and time as they are now."""
        elapsed_seconds = (
            0.0
            if self.started_at is None
            else self.monotonic() - self.started_at_seconds
        )
        return ScanStats.model_validate(
            counts.model_dump()
            | {
                "activity": self.activity,
                "error_count": len(self.error_ids),
                "elapsed_seconds": elapsed_seconds,
            }
        )
