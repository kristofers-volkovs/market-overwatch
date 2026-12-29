import asyncio
from datetime import timedelta
from unittest.mock import MagicMock

import pytest

from scenarios.harness.scan_workers import wait_for_scans_to_end
from src.app import DescribedTarget, ScanKind, ScanPool, ScanReportService, ScanStatus
from src.app.active_scan import ActiveScan
from src.products import VideoCard
from tests.app.conftest import SITE_WIDE_SEARCH_TARGET, FakeClock, make_request
from tests.conftest import FIXED_NOW, TARGET, AddStoredScan


@pytest.fixture(autouse=True)
def typing_scraper(scraper_mock: MagicMock) -> None:
    scraper_mock.product_class.return_value = VideoCard


class TestListUnended:
    async def test_running_and_waiting_scans_in_the_order_asked_for(
        self,
        scan_report_service: ScanReportService,
        scan_pool: ScanPool,
        clock: FakeClock,
    ) -> None:
        release = asyncio.Event()
        all_started = asyncio.Event()
        started: list[int] = []

        async def held_scan(scan: ActiveScan) -> ScanStatus:
            scan.activity = "fetching details 1/2"
            started.append(scan.scan_id)
            if len(started) == 3:
                all_started.set()
            await release.wait()
            return ScanStatus.FINISHED

        for _ in range(5):
            await scan_pool.submit(make_request(work=held_scan))
        await scan_pool.submit(
            make_request(
                target=SITE_WIDE_SEARCH_TARGET, kind=ScanKind.MANUAL, work=held_scan
            )
        )
        await asyncio.wait_for(all_started.wait(), timeout=1)
        clock.seconds += 252

        first = await scan_report_service.list_unended(page_number=1)
        second = await scan_report_service.list_unended(page_number=2)

        assert (first.page_number, first.page_count) == (1, 2)
        assert [scan.status for scan in first.scans] == [
            *[ScanStatus.RUNNING] * 3,
            *[ScanStatus.QUEUED] * 2,
        ]
        assert first.scans[0].stats.activity == "fetching details 1/2"
        assert first.scans[0].stats.elapsed_seconds == 252
        assert first.scans[0].target == DescribedTarget(
            category_name="Video card",
            category_path=TARGET.category_path,
            target_url=TARGET.display_url,
            search="",
            filter_lines=(),
        )
        assert first.scans[4].stats.activity == "queued"
        assert first.scans[4].stats.elapsed_seconds == 0
        [last] = second.scans
        assert (last.kind, last.target.search) == (ScanKind.MANUAL, "rtx 3060")
        release.set()
        await wait_for_scans_to_end()
        assert (await scan_report_service.list_unended(page_number=1)).scans == ()


class TestListEnded:
    async def test_newest_end_first_without_the_unended(
        self, scan_report_service: ScanReportService, add_stored_scan: AddStoredScan
    ) -> None:
        for minutes in (5, 30, 10, 20, 1, 40):
            await add_stored_scan(
                target=None,
                status=ScanStatus.PARTIAL,
                finished_at=FIXED_NOW + timedelta(minutes=minutes),
                stats={"pages_read": minutes},
            )
        await add_stored_scan(target=None)

        first = await scan_report_service.list_ended(
            page_number=1, include_shallow=True
        )
        second = await scan_report_service.list_ended(
            page_number=2, include_shallow=True
        )

        assert [scan.stats.pages_read for scan in first.scans] == [40, 30, 20, 10, 5]
        assert [scan.stats.pages_read for scan in second.scans] == [1]
        assert second.page_count == 2
        assert first.scans[0].status is ScanStatus.PARTIAL
        assert first.scans[0].finished_at == FIXED_NOW + timedelta(minutes=40)
        assert first.scans[0].target.category_name == "Video card"

    async def test_without_the_shallow_scans_the_pages_stay_full(
        self, scan_report_service: ScanReportService, add_stored_scan: AddStoredScan
    ) -> None:
        kinds = [ScanKind.DEEP, ScanKind.SHALLOW, ScanKind.MANUAL] * 2
        for minutes, kind in enumerate([*kinds, *kinds]):
            await add_stored_scan(
                target=None,
                kind=kind,
                status=ScanStatus.FAILED,
                finished_at=FIXED_NOW + timedelta(minutes=minutes),
            )

        first = await scan_report_service.list_ended(
            page_number=1, include_shallow=False
        )
        second = await scan_report_service.list_ended(
            page_number=2, include_shallow=False
        )

        assert (len(first.scans), len(second.scans), first.page_count) == (5, 3, 2)
        shown_kinds = {scan.kind for scan in [*first.scans, *second.scans]}
        assert shown_kinds == {ScanKind.DEEP, ScanKind.MANUAL}

    async def test_a_row_from_before_the_error_table(
        self, scan_report_service: ScanReportService, add_stored_scan: AddStoredScan
    ) -> None:
        await add_stored_scan(
            target=None,
            status=ScanStatus.FINISHED,
            finished_at=FIXED_NOW,
            stats={"pages_read": 2, "errors": ["ScraperError: HTTP 404"]},
        )

        [scan] = (
            await scan_report_service.list_ended(page_number=1, include_shallow=True)
        ).scans

        assert scan.stats.pages_read == 2
        # It has no saved error that a button could open.
        assert scan.stats.error_count == 0
