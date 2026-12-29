"""When a watched target is due for a scan, and for which."""

from dataclasses import dataclass
from datetime import datetime, timedelta

from src.db import LatestScanStarts, ScanKind


@dataclass(frozen=True, slots=True, kw_only=True)
class ScanIntervals:
    shallow: timedelta
    deep: timedelta


def due_scan_kind(
    *,
    now: datetime,
    latest_starts: LatestScanStarts | None,
    intervals: ScanIntervals,
) -> ScanKind | None:
    """Only the deep scan when both are due; None when neither is.

    `latest_starts` is None for a target that was never scanned.
    """
    if latest_starts is None or latest_starts.deep is None:
        return ScanKind.DEEP
    if now - latest_starts.deep >= intervals.deep:
        return ScanKind.DEEP
    if now - latest_starts.any_kind >= intervals.shallow:
        return ScanKind.SHALLOW
    return None
