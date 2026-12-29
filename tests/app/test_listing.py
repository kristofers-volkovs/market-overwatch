from unittest.mock import AsyncMock, MagicMock

import pytest
from pytest_mock import MockerFixture

from src.app import SKIP_DUPLICATE, ScanRecorder, ScanStatus
from src.app.active_scan import ActiveScan
from src.app.listing import ListingResult, SeenRow, error_line, read_listing
from src.scrapers import ScraperError
from tests.app.conftest import ServePages, make_page, make_request, make_row
from tests.conftest import FIXED_NOW, TARGET


@pytest.fixture
def recorder(mocker: MockerFixture) -> AsyncMock:
    mock: AsyncMock = mocker.AsyncMock(spec=ScanRecorder)
    return mock


def make_scan(*, page_limit: int = 5) -> ActiveScan:
    return ActiveScan(
        scan_id=1, request=make_request(page_limit=page_limit), monotonic=lambda: 0.0
    )


class TestReadListing:
    async def test_reads_every_page_up_to_the_limit(
        self, scraper_mock: MagicMock, serve_pages: ServePages, recorder: AsyncMock
    ) -> None:
        serve_pages(
            pages=[
                make_page(page_number=1, source_ids=["a", "b"]),
                make_page(page_number=2, source_ids=["c"]),
            ]
        )
        scan = make_scan()

        listing = await read_listing(
            scan=scan, scraper=scraper_mock, recorder=recorder, now=lambda: FIXED_NOW
        )

        assert listing == ListingResult(
            rows=tuple(
                SeenRow(row=make_row(source_id=source_id), seen_at=FIXED_NOW)
                for source_id in ("a", "b", "c")
            ),
            status=ScanStatus.FINISHED,
            error=None,
        )
        assert scan.counts.pages_read == 2
        assert scan.counts.rows_seen == 3
        assert scan.counts.skipped_rows == {}
        scraper_mock.list_pages.assert_called_once_with(target=TARGET, max_pages=5)

    async def test_progress_is_recorded_after_every_page(
        self, scraper_mock: MagicMock, serve_pages: ServePages, recorder: AsyncMock
    ) -> None:
        serve_pages(
            pages=[
                make_page(page_number=number, source_ids=[f"a{number}"]).model_copy(
                    update={"total_pages": 7}
                )
                for number in (1, 2, 3)
            ]
        )
        recorded: list[tuple[int, int, str]] = []

        async def record(scan: ActiveScan) -> None:
            counts = scan.counts
            recorded.append((counts.pages_read, counts.page_count, scan.activity))

        recorder.write_progress.side_effect = record

        await read_listing(
            scan=make_scan(page_limit=3),
            scraper=scraper_mock,
            recorder=recorder,
            now=lambda: FIXED_NOW,
        )

        assert recorded[:2] == [(1, 3, "listing page 2/3"), (2, 3, "listing page 3/3")]
        assert recorded[2][:2] == (3, 3)

    async def test_skipped_rows_are_summed_per_reason(
        self, scraper_mock: MagicMock, serve_pages: ServePages, recorder: AsyncMock
    ) -> None:
        serve_pages(
            pages=[
                make_page(
                    page_number=1, source_ids=["a"], skipped_rows={"no_price": 1}
                ),
                make_page(
                    page_number=2,
                    source_ids=["b"],
                    skipped_rows={"no_price": 2, "not_an_ad": 1},
                ),
            ]
        )
        scan = make_scan()

        listing = await read_listing(
            scan=scan, scraper=scraper_mock, recorder=recorder, now=lambda: FIXED_NOW
        )

        assert scan.counts.skipped_rows == {"no_price": 3, "not_an_ad": 1}
        assert scan.counts.rows_seen == 2 + 4
        assert len(listing.rows) == 2

    async def test_a_row_repeated_on_a_later_page_is_counted_as_duplicate(
        self, scraper_mock: MagicMock, serve_pages: ServePages, recorder: AsyncMock
    ) -> None:
        # A new ad pushed "b" from page 1 onto page 2 during the read.
        serve_pages(
            pages=[
                make_page(page_number=1, source_ids=["a", "b"]),
                make_page(page_number=2, source_ids=["b", "c"]),
            ]
        )
        scan = make_scan()

        listing = await read_listing(
            scan=scan, scraper=scraper_mock, recorder=recorder, now=lambda: FIXED_NOW
        )

        assert [seen.row.source_id for seen in listing.rows] == ["a", "b", "c"]
        assert scan.counts.skipped_rows == {SKIP_DUPLICATE: 1}
        assert scan.counts.rows_seen == 4

    async def test_of_a_row_twice_on_one_page_the_first_counts(
        self, scraper_mock: MagicMock, serve_pages: ServePages, recorder: AsyncMock
    ) -> None:
        first = make_row(source_id="a")
        repeated = first.model_copy(update={"title": "Another title"})
        serve_pages(pages=[make_page(page_number=1, rows=[first, repeated])])
        scan = make_scan()

        listing = await read_listing(
            scan=scan, scraper=scraper_mock, recorder=recorder, now=lambda: FIXED_NOW
        )

        assert [seen.row for seen in listing.rows] == [first]
        assert scan.counts.skipped_rows == {SKIP_DUPLICATE: 1}

    @pytest.mark.parametrize("error", [ScraperError("HTTP 503"), RuntimeError("broke")])
    async def test_an_error_after_page_one_keeps_its_rows(
        self,
        scraper_mock: MagicMock,
        serve_pages: ServePages,
        recorder: AsyncMock,
        error: Exception,
    ) -> None:
        serve_pages(
            pages=[make_page(page_number=1, source_ids=["a", "b"])], error=error
        )
        scan = make_scan()

        listing = await read_listing(
            scan=scan, scraper=scraper_mock, recorder=recorder, now=lambda: FIXED_NOW
        )

        assert listing.status is ScanStatus.PARTIAL
        assert listing.error == f"{type(error).__name__}: {error}"
        assert [seen.row.source_id for seen in listing.rows] == ["a", "b"]
        recorder.save_error.assert_awaited_once_with(scan=scan, error=error)

    async def test_what_is_posted_of_an_error_names_no_home_directory(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setenv("HOME", "/home/ann")

        assert error_line(ValueError("no\n /home/ann/x")) == "ValueError: no ~/x"

    async def test_an_error_on_page_one_reads_nothing(
        self, scraper_mock: MagicMock, serve_pages: ServePages, recorder: AsyncMock
    ) -> None:
        error = ScraperError("HTTP 404")
        serve_pages(pages=[], error=error)
        scan = make_scan()

        listing = await read_listing(
            scan=scan, scraper=scraper_mock, recorder=recorder, now=lambda: FIXED_NOW
        )

        assert listing == ListingResult(
            rows=(), status=ScanStatus.FAILED, error="ScraperError: HTTP 404"
        )
        assert scan.counts.pages_read == 0
