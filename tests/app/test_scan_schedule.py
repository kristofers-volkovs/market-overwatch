from datetime import timedelta

import pytest

from src.app.scan_schedule import ScanIntervals, due_scan_kind
from src.db import LatestScanStarts, ScanKind
from tests.conftest import FIXED_NOW

INTERVALS = ScanIntervals(shallow=timedelta(hours=1), deep=timedelta(hours=24))
SECOND = timedelta(seconds=1)


class TestDueScanKind:
    @pytest.mark.parametrize(
        ("since_any_scan", "since_deep_scan", "due"),
        [
            (timedelta(hours=1) - SECOND, timedelta(hours=1) - SECOND, None),
            (timedelta(hours=1), timedelta(hours=1), ScanKind.SHALLOW),
            (timedelta(hours=1), timedelta(hours=24) - SECOND, ScanKind.SHALLOW),
            (timedelta(minutes=1), timedelta(hours=24), ScanKind.DEEP),
            (timedelta(hours=1), timedelta(hours=24), ScanKind.DEEP),
            (timedelta(days=30), timedelta(days=30), ScanKind.DEEP),
            (timedelta(minutes=1), None, ScanKind.DEEP),
        ],
        ids=[
            "neither",
            "shallow after a deep scan",
            "shallow",
            "deep",
            "both",
            "both, long overdue",
            "no deep scan yet",
        ],
    )
    def test_scanned_before(
        self,
        since_any_scan: timedelta,
        since_deep_scan: timedelta | None,
        due: ScanKind | None,
    ) -> None:
        latest_starts = LatestScanStarts(
            any_kind=FIXED_NOW - since_any_scan,
            deep=None if since_deep_scan is None else FIXED_NOW - since_deep_scan,
        )

        assert (
            due_scan_kind(
                now=FIXED_NOW, latest_starts=latest_starts, intervals=INTERVALS
            )
            is due
        )

    def test_never_scanned(self) -> None:
        assert (
            due_scan_kind(now=FIXED_NOW, latest_starts=None, intervals=INTERVALS)
            is ScanKind.DEEP
        )
