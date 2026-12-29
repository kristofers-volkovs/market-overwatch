import asyncio
from collections.abc import Awaitable, Callable, Sequence
from datetime import datetime
from decimal import Decimal
from functools import partial
from typing import Any
from unittest.mock import MagicMock

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from src.app import ScanPool, ScanRecorder, ScanStats, TargetScanService
from src.app.active_scan import ScanRequest
from src.app.stored_rows import scan_target_from_stored
from src.db import (
    OverwatchTarget,
    Read,
    Scan,
    ScanStatus,
    Snapshot,
    StorageError,
    StoredError,
    StoredProduct,
)
from src.products import ListingRow, RawField, ScrapedProduct
from src.scrapers import ScraperError
from tests.app.conftest import (
    ServePages,
    make_page,
    make_request,
    make_row,
    product_from_row,
    table_rows,
    wait_for_scans_to_end,
)
from tests.conftest import FIXED_NOW, TARGET, AddStoredTarget

PAGE_LIMIT = 5
DETAIL_FIELDS = (RawField(key="condition", label="Stāvoklis:", value="lietota"),)


async def products(*, session: AsyncSession) -> list[dict[str, Any]]:
    return await table_rows(session=session, table=StoredProduct.__table__)


async def snapshots(*, session: AsyncSession) -> list[dict[str, Any]]:
    return await table_rows(session=session, table=Snapshot.__table__)


async def reads(*, session: AsyncSession) -> list[dict[str, Any]]:
    return await table_rows(session=session, table=Read.__table__)


async def scans(*, session: AsyncSession) -> list[dict[str, Any]]:
    return await table_rows(session=session, table=Scan.__table__)


def row_with(
    *,
    source_id: str,
    label: str = "Modelis:",
    value: str | None = None,
    price: Decimal = Decimal("100"),
) -> ListingRow:
    return make_row(source_id=source_id).model_copy(
        update={
            "row_fields": (RawField(key="", label=label, value=value or source_id),),
            "price": price,
        }
    )


def fail_details_of(*, scraper_mock: MagicMock, source_ids: Sequence[str]) -> None:
    """Make `fetch_product` raise for the given ads and work for the others."""

    async def fetch(*, row: ListingRow, scraped_at: datetime) -> ScrapedProduct:
        if row.source_id in source_ids:
            raise ScraperError(f"detail {row.source_id} down")
        return await product_from_row(row=row, scraped_at=scraped_at)

    scraper_mock.fetch_product.side_effect = fetch


async def error_messages(*, session: AsyncSession) -> list[str]:
    return [
        error["message"]
        for error in await table_rows(session=session, table=StoredError.__table__)
    ]


def scan_request(*, service: TargetScanService, target: OverwatchTarget) -> ScanRequest:
    return make_request(
        target=scan_target_from_stored(target=target),
        target_id=target.id,
        page_limit=PAGE_LIMIT,
        work=partial(service.scan_stored_target, target_id=target.id),
    )


type ScanTargetNow = Callable[[OverwatchTarget], Awaitable[None]]


@pytest.fixture
def scan(scan_pool: ScanPool, target_scan_service: TargetScanService) -> ScanTargetNow:
    """One scan through the real pool, to its end."""

    async def scan_to_end(target: OverwatchTarget) -> None:
        await scan_pool.submit(scan_request(service=target_scan_service, target=target))
        await wait_for_scans_to_end()

    return scan_to_end


class TestScanStoredTarget:
    async def test_new_product(
        self,
        scan: ScanTargetNow,
        add_stored_target: AddStoredTarget,
        scraper_mock: MagicMock,
        serve_pages: ServePages,
        session: AsyncSession,
    ) -> None:
        async def fetch(*, row: ListingRow, scraped_at: datetime) -> ScrapedProduct:
            return ScrapedProduct(
                source=row.source,
                source_id=row.source_id,
                url=row.url,
                category_path="electronics/computers/video",
                title=f"Detail title {row.source_id}",
                description=f"Description of {row.source_id}.",
                price=Decimal("999"),
                currency="EUR",
                raw_fields=DETAIL_FIELDS,
                scraped_at=scraped_at,
            )

        scraper_mock.fetch_product.side_effect = fetch
        target = await add_stored_target()
        serve_pages(pages=[make_page(page_number=1, source_ids=["a1", "a2"])])

        await scan(target)

        stored_products = await products(session=session)
        assert [
            (product["source"], product["source_id"], product["url"])
            for product in stored_products
        ] == [
            ("sslv", "a1", make_row(source_id="a1").url),
            ("sslv", "a2", make_row(source_id="a2").url),
        ]
        assert {product["category_path"] for product in stored_products} == {
            "electronics/computers/video"
        }
        assert {product["first_seen_at"] for product in stored_products} == {FIXED_NOW}
        stored_snapshots = await snapshots(session=session)
        first_snapshot = stored_snapshots[0]
        assert first_snapshot["product_id"] == stored_products[0]["id"]
        assert first_snapshot["title"] == "Card a1"
        assert first_snapshot["description"] == "Description of a1."
        assert first_snapshot["price"] == Decimal("100")
        assert first_snapshot["currency"] == "EUR"
        assert first_snapshot["raw_fields"] == [
            {"key": "condition", "label": "Stāvoklis:", "value": "lietota"}
        ]
        assert first_snapshot["row_fields"] == [
            {"key": "", "label": "Modelis:", "value": "a1"}
        ]
        assert first_snapshot["created_at"] == FIXED_NOW
        stored_scans = await scans(session=session)
        assert len(stored_scans) == 1
        stored_scan = stored_scans[0]
        stored_reads = await reads(session=session)
        assert [
            (read["product_id"], read["snapshot_id"], read["scan_id"], read["read_at"])
            for read in stored_reads
        ] == [
            (snapshot["product_id"], snapshot["id"], stored_scan["id"], FIXED_NOW)
            for snapshot in stored_snapshots
        ]
        assert stored_scan["target_id"] == target.id
        assert stored_scan["kind"] == "deep"
        assert stored_scan["status"] == "finished"
        assert stored_scan["started_at"] == FIXED_NOW
        assert stored_scan["finished_at"] == FIXED_NOW
        assert stored_scan["stats"] == ScanStats(
            pages_read=1,
            page_count=1,
            rows_seen=2,
            new_products=2,
            snapshots_written=2,
            details_fetched=2,
        ).model_dump(mode="json")
        scraper_mock.list_pages.assert_called_once_with(
            target=TARGET, max_pages=PAGE_LIMIT
        )
        scraper_mock.to_product.assert_not_called()

    async def test_second_identical_scan_writes_only_reads(
        self,
        scan: ScanTargetNow,
        add_stored_target: AddStoredTarget,
        scraper_mock: MagicMock,
        serve_pages: ServePages,
        session: AsyncSession,
    ) -> None:
        target = await add_stored_target()
        serve_pages(pages=[make_page(page_number=1, source_ids=["a1", "a2"])])
        await scan(target)
        scraper_mock.fetch_product.reset_mock()

        await scan(target)

        snapshot_ids = [snapshot["id"] for snapshot in await snapshots(session=session)]
        assert len(snapshot_ids) == 2
        assert [read["snapshot_id"] for read in await reads(session=session)] == [
            *snapshot_ids,
            *snapshot_ids,
        ]
        scraper_mock.fetch_product.assert_not_called()
        second_stats = (await scans(session=session))[1]["stats"]
        assert second_stats["seen_products"] == 2
        assert second_stats["new_products"] == 0
        assert second_stats["details_fetched"] == 0
        assert second_stats["snapshots_written"] == 0

    async def test_changed_row_gets_a_new_snapshot(
        self,
        scan: ScanTargetNow,
        add_stored_target: AddStoredTarget,
        scraper_mock: MagicMock,
        serve_pages: ServePages,
        session: AsyncSession,
    ) -> None:
        target = await add_stored_target()
        serve_pages(pages=[make_page(page_number=1, source_ids=["a1", "a2"])])
        await scan(target)
        snapshots_before = await snapshots(session=session)
        scraper_mock.fetch_product.reset_mock()
        serve_pages(
            pages=[
                make_page(
                    page_number=1,
                    rows=[
                        row_with(source_id="a1", value="changed"),
                        make_row(source_id="a2"),
                    ],
                )
            ]
        )

        await scan(target)

        snapshots_after = await snapshots(session=session)
        assert snapshots_after[:2] == snapshots_before
        assert len(snapshots_after) == 3
        new_snapshot = snapshots_after[2]
        assert new_snapshot["product_id"] == snapshots_before[0]["product_id"]
        assert new_snapshot["row_fields"] == [
            {"key": "", "label": "Modelis:", "value": "changed"}
        ]
        second_scan = (await scans(session=session))[1]
        second_scan_reads = [
            read
            for read in await reads(session=session)
            if read["scan_id"] == second_scan["id"]
        ]
        assert [read["snapshot_id"] for read in second_scan_reads] == [
            new_snapshot["id"],
            snapshots_before[1]["id"],
        ]
        assert scraper_mock.fetch_product.await_count == 1
        assert second_scan["stats"]["seen_products"] == 2
        assert second_scan["stats"]["details_fetched"] == 1
        assert second_scan["stats"]["snapshots_written"] == 1

    async def test_same_product_through_two_row_shapes(
        self,
        scan: ScanTargetNow,
        add_stored_target: AddStoredTarget,
        serve_pages: ServePages,
        session: AsyncSession,
    ) -> None:
        first_target = await add_stored_target()
        second_target = await add_stored_target(
            target=TARGET.model_copy(
                update={"display_url": "https://www.ss.lv/lv/electronics/search/"}
            )
        )
        serve_pages(pages=[make_page(page_number=1, source_ids=["a1"])])
        await scan(first_target)
        first_snapshot_id = (await snapshots(session=session))[0]["id"]

        serve_pages(
            pages=[
                make_page(
                    page_number=1, rows=[row_with(source_id="a1", label="Pagasts:")]
                )
            ]
        )
        await scan(second_target)

        assert len(await snapshots(session=session)) == 1

        serve_pages(
            pages=[
                make_page(
                    page_number=1,
                    rows=[
                        row_with(source_id="a1", label="Pagasts:", price=Decimal("90"))
                    ],
                )
            ]
        )
        await scan(second_target)

        stored_snapshots = await snapshots(session=session)
        assert len(stored_snapshots) == 2
        assert stored_snapshots[1]["price"] == Decimal("90")
        stored_scans = await scans(session=session)
        assert [stored_scan["target_id"] for stored_scan in stored_scans] == [
            first_target.id,
            second_target.id,
            second_target.id,
        ]
        assert [
            (read["scan_id"], read["snapshot_id"])
            for read in await reads(session=session)
        ] == [
            (stored_scans[0]["id"], first_snapshot_id),
            (stored_scans[1]["id"], first_snapshot_id),
            (stored_scans[2]["id"], stored_snapshots[1]["id"]),
        ]

    async def test_changed_product_whose_detail_fails(
        self,
        scan: ScanTargetNow,
        add_stored_target: AddStoredTarget,
        scraper_mock: MagicMock,
        serve_pages: ServePages,
        session: AsyncSession,
    ) -> None:
        target = await add_stored_target()
        serve_pages(pages=[make_page(page_number=1, source_ids=["a1"])])
        await scan(target)
        old_snapshot_id = (await snapshots(session=session))[0]["id"]
        fail_details_of(scraper_mock=scraper_mock, source_ids=["a1"])
        serve_pages(
            pages=[
                make_page(
                    page_number=1, rows=[row_with(source_id="a1", value="changed")]
                )
            ]
        )

        await scan(target)

        assert len(await snapshots(session=session)) == 1
        second_scan = (await scans(session=session))[1]
        _, second_read = await reads(session=session)
        assert second_read["scan_id"] == second_scan["id"]
        assert second_read["snapshot_id"] == old_snapshot_id
        assert second_scan["status"] == "finished"
        assert second_scan["stats"]["error_count"] == 1
        assert await error_messages(session=session) == ["detail a1 down"]
        assert second_scan["stats"]["seen_products"] == 1
        assert second_scan["stats"]["details_fetched"] == 0
        assert second_scan["stats"]["snapshots_written"] == 0

    async def test_new_product_whose_detail_fails(
        self,
        scan: ScanTargetNow,
        add_stored_target: AddStoredTarget,
        scraper_mock: MagicMock,
        serve_pages: ServePages,
        session: AsyncSession,
    ) -> None:
        target = await add_stored_target()
        serve_pages(pages=[make_page(page_number=1, source_ids=["a1"])])
        fail_details_of(scraper_mock=scraper_mock, source_ids=["a1"])

        await scan(target)

        assert await products(session=session) == []
        assert await reads(session=session) == []
        first_stats = (await scans(session=session))[0]["stats"]
        assert first_stats["error_count"] == 1
        assert await error_messages(session=session) == ["detail a1 down"]
        assert first_stats["new_products"] == 0

        fail_details_of(scraper_mock=scraper_mock, source_ids=[])
        await scan(target)

        assert [
            product["source_id"] for product in await products(session=session)
        ] == ["a1"]
        assert len(await snapshots(session=session)) == 1
        assert len(await reads(session=session)) == 1

    async def test_progress_is_committed_with_every_ad(
        self,
        scan_pool: ScanPool,
        target_scan_service: TargetScanService,
        add_stored_target: AddStoredTarget,
        scraper_mock: MagicMock,
        serve_pages: ServePages,
        session: AsyncSession,
    ) -> None:
        third_ad_reached = asyncio.Event()

        async def fetch(*, row: ListingRow, scraped_at: datetime) -> ScrapedProduct:
            if row.source_id == "a3":
                third_ad_reached.set()
                await asyncio.Event().wait()
            return await product_from_row(row=row, scraped_at=scraped_at)

        scraper_mock.fetch_product.side_effect = fetch
        target = await add_stored_target()
        serve_pages(pages=[make_page(page_number=1, source_ids=["a1", "a2", "a3"])])

        await scan_pool.submit(scan_request(service=target_scan_service, target=target))
        await asyncio.wait_for(third_ad_reached.wait(), timeout=1)
        # As when the application stops in the middle of a scan.
        await scan_pool.close()

        assert [
            product["source_id"] for product in await products(session=session)
        ] == ["a1", "a2"]
        assert len(await snapshots(session=session)) == 2
        assert len(await reads(session=session)) == 2
        stored_scan = (await scans(session=session))[0]
        assert stored_scan["status"] == "running"
        assert stored_scan["stats"]["new_products"] == 2
        assert stored_scan["stats"]["activity"] == "fetching details 2/3"

    async def test_an_ad_whose_progress_is_not_written_is_not_stored(
        self,
        target_scan_service: TargetScanService,
        scan_recorder: ScanRecorder,
        add_stored_target: AddStoredTarget,
        serve_pages: ServePages,
        session: AsyncSession,
    ) -> None:
        serve_pages(pages=[make_page(page_number=1, source_ids=["a1"])])
        target = await add_stored_target()
        active_scan = await scan_recorder.add(
            scan_request(service=target_scan_service, target=target)
        )
        await scan_recorder.end(scan=active_scan, status=ScanStatus.FAILED)

        with pytest.raises(StorageError):
            await target_scan_service.scan_stored_target(
                active_scan, target_id=target.id
            )

        assert await products(session=session) == []
        assert active_scan.counts.new_products == 0

    async def test_list_page_fails_after_page_one(
        self,
        scan: ScanTargetNow,
        add_stored_target: AddStoredTarget,
        serve_pages: ServePages,
        session: AsyncSession,
    ) -> None:
        target = await add_stored_target()
        serve_pages(
            pages=[make_page(page_number=1, source_ids=["a1", "a2"])],
            error=ScraperError("page 2 down"),
        )

        await scan(target)

        assert len(await reads(session=session)) == 2
        stored_scan = (await scans(session=session))[0]
        assert stored_scan["status"] == "partial"
        assert stored_scan["stats"]["pages_read"] == 1
        assert stored_scan["stats"]["new_products"] == 2
        assert stored_scan["stats"]["error_count"] == 1
        assert await error_messages(session=session) == ["page 2 down"]

    async def test_list_fails_before_any_page(
        self,
        scan: ScanTargetNow,
        add_stored_target: AddStoredTarget,
        serve_pages: ServePages,
        session: AsyncSession,
    ) -> None:
        target = await add_stored_target()
        serve_pages(pages=[], error=ScraperError("filter was not stored"))

        await scan(target)

        assert await reads(session=session) == []
        stored_scan = (await scans(session=session))[0]
        assert stored_scan["status"] == "failed"
        assert stored_scan["finished_at"] == FIXED_NOW
        assert stored_scan["stats"]["pages_read"] == 0
        assert stored_scan["stats"]["error_count"] == 1
        assert await error_messages(session=session) == ["filter was not stored"]

    async def test_detail_errors_alone_leave_the_scan_finished(
        self,
        scan: ScanTargetNow,
        add_stored_target: AddStoredTarget,
        scraper_mock: MagicMock,
        serve_pages: ServePages,
        session: AsyncSession,
    ) -> None:
        target = await add_stored_target()
        serve_pages(pages=[make_page(page_number=1, source_ids=["a1", "a2"])])
        fail_details_of(scraper_mock=scraper_mock, source_ids=["a1"])

        await scan(target)

        stored_scan = (await scans(session=session))[0]
        assert stored_scan["status"] == "finished"
        assert stored_scan["stats"]["error_count"] == 1
        assert stored_scan["stats"]["new_products"] == 1
        assert stored_scan["stats"]["details_fetched"] == 1

    async def test_removed_target_is_skipped(
        self,
        scan: ScanTargetNow,
        add_stored_target: AddStoredTarget,
        scraper_mock: MagicMock,
        session: AsyncSession,
    ) -> None:
        target = await add_stored_target(is_deleted=True)

        await scan(target)

        assert await scans(session=session) == []
        assert scraper_mock.mock_calls == []

    async def test_same_ad_on_two_pages_gets_one_read(
        self,
        scan: ScanTargetNow,
        add_stored_target: AddStoredTarget,
        serve_pages: ServePages,
        session: AsyncSession,
    ) -> None:
        target = await add_stored_target()
        serve_pages(
            pages=[
                make_page(page_number=1, source_ids=["a1"]),
                make_page(page_number=2, source_ids=["a1"]),
            ]
        )

        await scan(target)

        assert len(await reads(session=session)) == 1
        stats = (await scans(session=session))[0]["stats"]
        assert stats["skipped_rows"] == {"duplicate": 1}
        assert stats["rows_seen"] == 2
