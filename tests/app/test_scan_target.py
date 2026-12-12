import asyncio
import logging
from collections.abc import Sequence
from datetime import datetime
from decimal import Decimal
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from pytest_mock import MockerFixture
from sqlalchemy import FromClause, select
from sqlalchemy.ext.asyncio import AsyncSession

from src.app import TargetScanService, TargetScanStats, scan_target_from_row
from src.db import (
    OverwatchTarget,
    ProductRepository,
    Read,
    Scan,
    ScanKind,
    Snapshot,
    StoredProduct,
)
from src.db.repositories.protocols import ProductRepositoryProtocol
from src.products import FilterValue, ListingRow, RawField, ScrapedProduct
from src.scrapers import ScraperError
from src.scrapers.protocols import ListingPage, ScanTarget
from tests.app.conftest import (
    FIXED_NOW,
    MONOTONIC_STEP_SECONDS,
    TARGET,
    AddStoredTarget,
    BuildTargetScanService,
    ServePages,
    make_page,
    make_row,
    product_from_row,
)

PAGE_LIMIT = 5
DETAIL_FIELDS = (RawField(key="condition", label="Stāvoklis:", value="lietota"),)


async def table_rows(
    *, session: AsyncSession, table: FromClause
) -> list[dict[str, Any]]:
    """Every row of `table` by id, read by SQL past the session's identity map."""
    result = await session.execute(select(table).order_by(table.c.id))
    return [dict(row._mapping) for row in result]


async def products(*, session: AsyncSession) -> list[dict[str, Any]]:
    return await table_rows(session=session, table=StoredProduct.__table__)


async def snapshots(*, session: AsyncSession) -> list[dict[str, Any]]:
    return await table_rows(session=session, table=Snapshot.__table__)


async def reads(*, session: AsyncSession) -> list[dict[str, Any]]:
    return await table_rows(session=session, table=Read.__table__)


async def scans(*, session: AsyncSession) -> list[dict[str, Any]]:
    return await table_rows(session=session, table=Scan.__table__)


def page_of(*, rows: Sequence[ListingRow], page_number: int = 1) -> ListingPage:
    return ListingPage(
        page_number=page_number,
        total_pages=page_number,
        rows=tuple(rows),
        skipped_rows={},
    )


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


async def scan(*, service: TargetScanService, target: OverwatchTarget) -> None:
    await service.scan_target(
        target_id=target.id, kind=ScanKind.DEEP, page_limit=PAGE_LIMIT
    )


class TestScanTarget:
    async def test_new_product(
        self,
        target_scan_service: TargetScanService,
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

        await scan(service=target_scan_service, target=target)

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
        assert stored_scan["stats"] == TargetScanStats(
            pages_read=1,
            rows_seen=2,
            new_products=2,
            seen_products=0,
            snapshots_written=2,
            details_fetched=2,
            skipped_rows={},
            errors=(),
            elapsed_seconds=MONOTONIC_STEP_SECONDS,
        ).model_dump(mode="json")

    async def test_second_identical_scan_writes_only_reads(
        self,
        target_scan_service: TargetScanService,
        add_stored_target: AddStoredTarget,
        scraper_mock: MagicMock,
        serve_pages: ServePages,
        session: AsyncSession,
    ) -> None:
        target = await add_stored_target()
        serve_pages(pages=[make_page(page_number=1, source_ids=["a1", "a2"])])
        await scan(service=target_scan_service, target=target)
        scraper_mock.fetch_product.reset_mock()

        await scan(service=target_scan_service, target=target)

        assert len(await snapshots(session=session)) == 2
        stored_reads = await reads(session=session)
        assert len(stored_reads) == 4
        snapshot_ids_by_product: dict[int, set[int]] = {}
        for read in stored_reads:
            snapshot_ids_by_product.setdefault(read["product_id"], set()).add(
                read["snapshot_id"]
            )
        assert all(len(ids) == 1 for ids in snapshot_ids_by_product.values())
        scraper_mock.fetch_product.assert_not_called()
        second_stats = (await scans(session=session))[1]["stats"]
        assert second_stats["seen_products"] == 2
        assert second_stats["new_products"] == 0
        assert second_stats["details_fetched"] == 0
        assert second_stats["snapshots_written"] == 0

    async def test_changed_row_gets_a_new_snapshot(
        self,
        target_scan_service: TargetScanService,
        add_stored_target: AddStoredTarget,
        scraper_mock: MagicMock,
        serve_pages: ServePages,
        session: AsyncSession,
    ) -> None:
        target = await add_stored_target()
        serve_pages(pages=[make_page(page_number=1, source_ids=["a1", "a2"])])
        await scan(service=target_scan_service, target=target)
        snapshots_before = await snapshots(session=session)
        scraper_mock.fetch_product.reset_mock()
        serve_pages(
            pages=[
                page_of(
                    rows=[
                        row_with(source_id="a1", value="changed"),
                        make_row(source_id="a2"),
                    ]
                )
            ]
        )

        await scan(service=target_scan_service, target=target)

        snapshots_after = await snapshots(session=session)
        assert snapshots_after[:2] == snapshots_before
        assert len(snapshots_after) == 3
        new_snapshot = snapshots_after[2]
        assert new_snapshot["product_id"] == snapshots_before[0]["product_id"]
        assert new_snapshot["row_fields"] == [
            {"key": "", "label": "Modelis:", "value": "changed"}
        ]
        second_scan_id = (await scans(session=session))[1]["id"]
        second_scan_reads = [
            read
            for read in await reads(session=session)
            if read["scan_id"] == second_scan_id
        ]
        assert [read["snapshot_id"] for read in second_scan_reads] == [
            new_snapshot["id"],
            snapshots_before[1]["id"],
        ]
        assert scraper_mock.fetch_product.await_count == 1

    async def test_same_product_through_two_row_shapes(
        self,
        target_scan_service: TargetScanService,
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
        await scan(service=target_scan_service, target=first_target)
        first_snapshot_id = (await snapshots(session=session))[0]["id"]

        serve_pages(pages=[page_of(rows=[row_with(source_id="a1", label="Pagasts:")])])
        await scan(service=target_scan_service, target=second_target)

        assert len(await snapshots(session=session)) == 1
        assert (await reads(session=session))[-1]["snapshot_id"] == first_snapshot_id

        serve_pages(
            pages=[
                page_of(
                    rows=[
                        row_with(source_id="a1", label="Pagasts:", price=Decimal("90"))
                    ]
                )
            ]
        )
        await scan(service=target_scan_service, target=second_target)

        stored_snapshots = await snapshots(session=session)
        assert len(stored_snapshots) == 2
        assert stored_snapshots[1]["price"] == Decimal("90")
        assert (await reads(session=session))[-1]["snapshot_id"] == stored_snapshots[1][
            "id"
        ]

    async def test_changed_product_whose_detail_fails(
        self,
        target_scan_service: TargetScanService,
        add_stored_target: AddStoredTarget,
        scraper_mock: MagicMock,
        serve_pages: ServePages,
        session: AsyncSession,
    ) -> None:
        target = await add_stored_target()
        serve_pages(pages=[make_page(page_number=1, source_ids=["a1"])])
        await scan(service=target_scan_service, target=target)
        old_snapshot_id = (await snapshots(session=session))[0]["id"]
        fail_details_of(scraper_mock=scraper_mock, source_ids=["a1"])
        serve_pages(pages=[page_of(rows=[row_with(source_id="a1", value="changed")])])

        await scan(service=target_scan_service, target=target)

        assert len(await snapshots(session=session)) == 1
        assert (await reads(session=session))[-1]["snapshot_id"] == old_snapshot_id
        second_scan = (await scans(session=session))[1]
        assert second_scan["status"] == "finished"
        assert second_scan["stats"]["errors"] == ["ScraperError: detail a1 down"]
        assert second_scan["stats"]["seen_products"] == 1
        assert second_scan["stats"]["details_fetched"] == 0
        assert second_scan["stats"]["snapshots_written"] == 0

    async def test_new_product_whose_detail_fails(
        self,
        target_scan_service: TargetScanService,
        add_stored_target: AddStoredTarget,
        scraper_mock: MagicMock,
        serve_pages: ServePages,
        session: AsyncSession,
    ) -> None:
        target = await add_stored_target()
        serve_pages(pages=[make_page(page_number=1, source_ids=["a1"])])
        fail_details_of(scraper_mock=scraper_mock, source_ids=["a1"])

        await scan(service=target_scan_service, target=target)

        assert await products(session=session) == []
        assert await reads(session=session) == []
        first_stats = (await scans(session=session))[0]["stats"]
        assert first_stats["errors"] == ["ScraperError: detail a1 down"]
        assert first_stats["new_products"] == 0

        fail_details_of(scraper_mock=scraper_mock, source_ids=[])
        await scan(service=target_scan_service, target=target)

        assert [
            product["source_id"] for product in await products(session=session)
        ] == ["a1"]
        assert len(await snapshots(session=session)) == 1
        assert len(await reads(session=session)) == 1

    async def test_commit_after_every_ad(
        self,
        target_scan_service: TargetScanService,
        add_stored_target: AddStoredTarget,
        scraper_mock: MagicMock,
        serve_pages: ServePages,
        session: AsyncSession,
    ) -> None:
        async def fetch(*, row: ListingRow, scraped_at: datetime) -> ScrapedProduct:
            if row.source_id == "a3":
                raise asyncio.CancelledError
            return await product_from_row(row=row, scraped_at=scraped_at)

        scraper_mock.fetch_product.side_effect = fetch
        target = await add_stored_target()
        serve_pages(pages=[make_page(page_number=1, source_ids=["a1", "a2", "a3"])])

        with pytest.raises(asyncio.CancelledError):
            await scan(service=target_scan_service, target=target)

        assert [
            product["source_id"] for product in await products(session=session)
        ] == [
            "a1",
            "a2",
        ]
        assert len(await snapshots(session=session)) == 2
        assert len(await reads(session=session)) == 2

    async def test_list_page_fails_after_page_one(
        self,
        target_scan_service: TargetScanService,
        add_stored_target: AddStoredTarget,
        serve_pages: ServePages,
        session: AsyncSession,
    ) -> None:
        target = await add_stored_target()
        serve_pages(
            pages=[make_page(page_number=1, source_ids=["a1", "a2"])],
            error=ScraperError("page 2 down"),
        )

        await scan(service=target_scan_service, target=target)

        assert len(await reads(session=session)) == 2
        stored_scan = (await scans(session=session))[0]
        assert stored_scan["status"] == "partial"
        assert stored_scan["stats"]["pages_read"] == 1
        assert stored_scan["stats"]["new_products"] == 2
        assert stored_scan["stats"]["errors"] == ["ScraperError: page 2 down"]

    async def test_list_fails_before_any_page(
        self,
        target_scan_service: TargetScanService,
        add_stored_target: AddStoredTarget,
        serve_pages: ServePages,
        session: AsyncSession,
    ) -> None:
        target = await add_stored_target()
        serve_pages(pages=[], error=ScraperError("filter was not stored"))

        await scan(service=target_scan_service, target=target)

        assert await reads(session=session) == []
        stored_scan = (await scans(session=session))[0]
        assert stored_scan["status"] == "failed"
        assert stored_scan["finished_at"] == FIXED_NOW
        assert stored_scan["stats"]["pages_read"] == 0
        assert stored_scan["stats"]["errors"] == ["ScraperError: filter was not stored"]

    async def test_detail_errors_alone_leave_the_scan_finished(
        self,
        target_scan_service: TargetScanService,
        add_stored_target: AddStoredTarget,
        scraper_mock: MagicMock,
        serve_pages: ServePages,
        session: AsyncSession,
    ) -> None:
        target = await add_stored_target()
        serve_pages(pages=[make_page(page_number=1, source_ids=["a1", "a2"])])
        fail_details_of(scraper_mock=scraper_mock, source_ids=["a1"])

        await scan(service=target_scan_service, target=target)

        stored_scan = (await scans(session=session))[0]
        assert stored_scan["status"] == "finished"
        assert stored_scan["stats"]["errors"] == ["ScraperError: detail a1 down"]
        assert stored_scan["stats"]["new_products"] == 1
        assert stored_scan["stats"]["details_fetched"] == 1

    async def test_unexpected_exception_marks_the_scan_failed(
        self,
        build_target_scan_service: BuildTargetScanService,
        add_stored_target: AddStoredTarget,
        serve_pages: ServePages,
        session: AsyncSession,
        mocker: MockerFixture,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        real_repository = ProductRepository()
        broken_repository: AsyncMock = mocker.AsyncMock(spec=ProductRepositoryProtocol)
        broken_repository.get_by_source_id.side_effect = (
            real_repository.get_by_source_id
        )
        products_added: list[StoredProduct] = []

        async def add_then_break(
            *, session: AsyncSession, instance: StoredProduct
        ) -> StoredProduct:
            if products_added:
                raise RuntimeError("database broke")
            products_added.append(instance)
            return await real_repository.add(session=session, instance=instance)

        broken_repository.add.side_effect = add_then_break
        service = build_target_scan_service(product_repository=broken_repository)
        target = await add_stored_target()
        serve_pages(pages=[make_page(page_number=1, source_ids=["a1", "a2", "a3"])])

        await scan(service=service, target=target)

        assert [
            product["source_id"] for product in await products(session=session)
        ] == ["a1"]
        stored_scan = (await scans(session=session))[0]
        assert stored_scan["status"] == "failed"
        assert stored_scan["finished_at"] == FIXED_NOW
        assert stored_scan["stats"]["new_products"] == 1
        assert stored_scan["stats"]["details_fetched"] == 2
        error_lines = [
            record.getMessage()
            for record in caplog.records
            if record.levelno == logging.ERROR and record.getMessage() != "Trace:"
        ]
        assert [line for line in error_lines if not line.startswith("  ")] == [
            "RuntimeError: database broke"
        ]

    async def test_removed_target_is_skipped(
        self,
        target_scan_service: TargetScanService,
        add_stored_target: AddStoredTarget,
        scraper_mock: MagicMock,
        session: AsyncSession,
    ) -> None:
        target = await add_stored_target(is_deleted=True)

        await scan(service=target_scan_service, target=target)

        assert await scans(session=session) == []
        assert scraper_mock.mock_calls == []

    async def test_unknown_target_is_skipped(
        self,
        target_scan_service: TargetScanService,
        scraper_mock: MagicMock,
        session: AsyncSession,
    ) -> None:
        await target_scan_service.scan_target(
            target_id=999_999, kind=ScanKind.DEEP, page_limit=PAGE_LIMIT
        )

        assert await scans(session=session) == []
        assert scraper_mock.mock_calls == []

    async def test_same_ad_on_two_pages_gets_one_read(
        self,
        target_scan_service: TargetScanService,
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

        await scan(service=target_scan_service, target=target)

        assert len(await reads(session=session)) == 1
        stats = (await scans(session=session))[0]["stats"]
        assert stats["skipped_rows"] == {"duplicate": 1}
        assert stats["rows_seen"] == 2

    async def test_never_types_a_product(
        self,
        target_scan_service: TargetScanService,
        add_stored_target: AddStoredTarget,
        scraper_mock: MagicMock,
        serve_pages: ServePages,
    ) -> None:
        target = await add_stored_target()
        serve_pages(pages=[make_page(page_number=1, source_ids=["a1", "a2"])])

        await scan(service=target_scan_service, target=target)

        scraper_mock.to_product.assert_not_called()


class TestScanTargetFromRow:
    async def test_scan_target_from_row(
        self, add_stored_target: AddStoredTarget, session: AsyncSession
    ) -> None:
        original = ScanTarget(
            source="sslv",
            category_path="electronics/computers/video",
            display_url="https://www.ss.lv/lv/electronics/computers/video/sell/",
            search="rtx 3060",
            filters=(
                FilterValue(
                    key="topt[8]", label="Cena", maximum="300", display="līdz 300"
                ),
                FilterValue(
                    key="opt[352]", label="Stāvoklis", value="1", display="lietota"
                ),
            ),
            payload={
                "list_url": "https://www.ss.lv/lv/electronics/computers/video/sell/"
            },
        )
        stored = await add_stored_target(target=original)
        await session.refresh(stored)

        assert scan_target_from_row(target=stored) == original
