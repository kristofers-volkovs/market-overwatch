"""A scan from the moment it is asked for until it ends: what it is and how far it is."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from uuid import UUID

from src.app.dto import ScanStats
from src.db import ScanKind, ScanStatus
from src.scrapers.protocols import ScanTarget

type ScanWork = Callable[[ActiveScan], Awaitable[ScanStatus | None]]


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
    # Without what is kept beside it here; `stats()` has all of it.
    counts: ScanStats = field(default_factory=ScanStats)
    error_ids: list[UUID] = field(default_factory=list)
    # One line per error, those that could not be saved included.
    error_lines: list[str] = field(default_factory=list)
    # On the monotonic clock; None while it waits.
    started_at_seconds: float | None = None

    @property
    def is_started(self) -> bool:
        return self.started_at_seconds is not None

    def start(self) -> None:
        self.started_at_seconds = self.monotonic()

    def stats(self) -> ScanStats:
        return self.stats_with(self.counts)

    def stats_with(self, counts: ScanStats) -> ScanStats:
        """These counts, with the activity, errors and time as they are now."""
        elapsed_seconds = (
            0.0
            if self.started_at_seconds is None
            else self.monotonic() - self.started_at_seconds
        )
        return counts.model_copy(
            update={
                "activity": self.activity,
                "error_count": len(self.error_ids),
                "elapsed_seconds": elapsed_seconds,
            }
        )
