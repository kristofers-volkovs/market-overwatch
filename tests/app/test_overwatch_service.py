import asyncio
from collections.abc import Sequence
from datetime import timedelta
from decimal import Decimal
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from pydantic import ValidationError
from pytest_mock import MockerFixture
from sqlalchemy.ext.asyncio import AsyncSession

from scenarios.harness.scan_workers import scan_workers
from src.app import (
    CsvFile,
    DuplicateTargetError,
    FilterFormError,
    InvalidScrapeTargetError,
    OverwatchService,
    OverwatchTargetAdded,
    ScanAlreadyQueuedError,
    ScanPool,
    TargetNotFoundError,
)
from src.app.active_scan import ActiveScan, ScanRequest
from src.app.scan_label import category_name
from src.db import (
    OverwatchTarget,
    Read,
    Scan,
    ScanKind,
    ScanStatus,
    Snapshot,
    StoredError,
    StoredProduct,
)
from src.products import (
    FilterValue,
    GenericProduct,
    Product,
    RawField,
    ScrapedProduct,
    VideoCard,
)
from src.scrapers import ScraperError
from src.scrapers.protocols import ScanTarget
from tests.app.conftest import SITE_WIDE_SEARCH_TARGET, read_csv, table_rows
from tests.conftest import (
    FIXED_NOW,
    TARGET,
    AddStoredProduct,
    AddStoredRead,
    AddStoredScan,
    AddStoredSnapshot,
    AddStoredTarget,
)

URL = "https://www.ss.lv/lv/electronics/computers/video/"
LIST_URL = "https://www.ss.lv/lv/electronics/computers/video/sell/"
VIDEO_TARGET = TARGET.model_copy(update={"payload": {"list_url": LIST_URL}})
UNMAPPED_TARGET = ScanTarget(
    source="sslv",
    category_path="other/things",
    display_url="https://www.ss.lv/lv/other/things/sell/",
    payload={"list_url": "https://www.ss.lv/lv/other/things/sell/"},
)
SEARCH_IN_VIDEO_TARGET = VIDEO_TARGET.model_copy(update={"search": "rtx 3060"})
PRICE_MAXIMUM = FilterValue(key="price", label="Cena", maximum="300", display="max 300")
CONDITION = FilterValue(
    key="condition", label="Stāvoklis", value="used", display="lietota"
)
CONDITION_RELABELLED = FilterValue(
    key="condition", label="Condition", value="used", display="used"
)
PRICE_MAXIMUM_RELABELLED = FilterValue(
    key="price", label="Price", maximum="300", display="up to 300"
)
OTHER_SOURCE = "elsewhere"


def product_class_for(*, category_path: str) -> type[Product]:
    return VideoCard if category_path == TARGET.category_path else GenericProduct


def typed_product(*, scraped: ScrapedProduct) -> Product:
    product_class = product_class_for(category_path=scraped.category_path)
    return product_class.model_validate(scraped.model_dump())


@pytest.fixture(autouse=True)
def typing_scraper(scraper_mock: MagicMock) -> None:
    scraper_mock.resolve_target.return_value = VIDEO_TARGET
    scraper_mock.product_class.side_effect = product_class_for
    scraper_mock.to_product.side_effect = typed_product


@pytest.fixture
def scan_recorder(scan_recorder_mock: AsyncMock) -> AsyncMock:
    """What a scan writes beside a test's own queries would mix up its savepoints."""
    return scan_recorder_mock


async def targets(*, session: AsyncSession) -> list[dict[str, Any]]:
    return await table_rows(session=session, table=OverwatchTarget.__table__)


def scan_reached(target_scan_service_mock: AsyncMock) -> asyncio.Future[ScanRequest]:
    """The request of the first scan that reaches the scan service."""
    reached: asyncio.Future[ScanRequest] = asyncio.get_running_loop().create_future()

    async def record_scan(scan: ActiveScan, **_: object) -> ScanStatus:
        reached.set_result(scan.request)
        return ScanStatus.FINISHED

    target_scan_service_mock.scan_stored_target.side_effect = record_scan
    return reached


def assert_deep_scan(
    *, request: ScanRequest, target_id: int, target: ScanTarget
) -> None:
    assert (request.target_id, request.target) == (target_id, target)
    assert (request.kind, request.page_limit) == (ScanKind.DEEP, 20)


def csv_rows(csv_file: CsvFile) -> list[dict[str, str]]:
    _, rows = read_csv(csv_file.content)
    return rows


class TestAddTarget:
    async def test_stores_the_target_as_resolved(
        self, overwatch_service: OverwatchService, session: AsyncSession
    ) -> None:
        added = await overwatch_service.add_target(
            url=URL, search=None, filters=[PRICE_MAXIMUM]
        )

        [row] = await targets(session=session)
        assert row["id"] == added.target_id
        assert row["source"] == "sslv"
        assert row["category_path"] == VIDEO_TARGET.category_path
        assert row["display_url"] == VIDEO_TARGET.display_url
        assert row["search"] == ""
        assert row["payload"] == {"list_url": LIST_URL}
        assert row["filters"] == [PRICE_MAXIMUM.model_dump()]
        assert row["created_at"] == FIXED_NOW
        assert row["is_deleted"] is False
        assert row["deleted_at"] is None

    async def test_queues_a_deep_scan_of_twenty_pages(
        self, overwatch_service: OverwatchService, target_scan_service_mock: AsyncMock
    ) -> None:
        reached = scan_reached(target_scan_service_mock)

        added = await overwatch_service.add_target(
            url=URL, search=None, filters=[PRICE_MAXIMUM]
        )
        request = await asyncio.wait_for(reached, timeout=1)

        assert_deep_scan(
            request=request,
            target_id=added.target_id,
            target=VIDEO_TARGET.model_copy(update={"filters": (PRICE_MAXIMUM,)}),
        )
        assert added.target_url == VIDEO_TARGET.display_url
        assert added.search == ""
        assert added.filter_lines == ("Cena: max 300",)
        assert added.scan_queued

    async def test_a_first_scan_that_cannot_be_queued_is_told_apart(
        self,
        overwatch_service: OverwatchService,
        scan_recorder: AsyncMock,
        session: AsyncSession,
    ) -> None:
        scan_recorder.add.side_effect = OSError("database away")

        added = await overwatch_service.add_target(url=URL, search=None, filters=())

        assert not added.scan_queued
        assert [row["id"] for row in await targets(session=session)] == [
            added.target_id
        ]
        [error] = await table_rows(session=session, table=StoredError.__table__)
        assert error["message"] == "database away"

    async def test_a_first_scan_the_scheduler_queued_before_is_no_failure(
        self,
        overwatch_service: OverwatchService,
        scan_pool: ScanPool,
        mocker: MockerFixture,
        session: AsyncSession,
    ) -> None:
        mocker.patch.object(scan_pool, "has_target", return_value=True)

        added = await overwatch_service.add_target(url=URL, search=None, filters=())

        assert added.scan_queued
        assert await table_rows(session=session, table=StoredError.__table__) == []

    async def test_refuses_an_equal_target(
        self, overwatch_service: OverwatchService, session: AsyncSession
    ) -> None:
        await overwatch_service.add_target(
            url=URL, search=None, filters=[PRICE_MAXIMUM, CONDITION]
        )

        with pytest.raises(DuplicateTargetError):
            await overwatch_service.add_target(
                url=URL,
                search=None,
                filters=[CONDITION_RELABELLED, PRICE_MAXIMUM_RELABELLED],
            )

        assert len(await targets(session=session)) == 1

    @pytest.mark.parametrize(
        ("second_target", "second_filters"),
        [
            pytest.param(
                VIDEO_TARGET,
                [PRICE_MAXIMUM.model_copy(update={"maximum": "400"})],
                id="another maximum",
            ),
            pytest.param(SEARCH_IN_VIDEO_TARGET, [PRICE_MAXIMUM], id="another search"),
            pytest.param(UNMAPPED_TARGET, [PRICE_MAXIMUM], id="another category"),
            pytest.param(
                VIDEO_TARGET, [PRICE_MAXIMUM, CONDITION], id="one filter more"
            ),
        ],
    )
    async def test_adds_a_target_that_differs(
        self,
        overwatch_service: OverwatchService,
        scraper_mock: MagicMock,
        session: AsyncSession,
        second_target: ScanTarget,
        second_filters: Sequence[FilterValue],
    ) -> None:
        await overwatch_service.add_target(
            url=URL, search=None, filters=[PRICE_MAXIMUM]
        )
        scraper_mock.resolve_target.return_value = second_target

        await overwatch_service.add_target(url=URL, search=None, filters=second_filters)

        assert len(await targets(session=session)) == 2

    async def test_of_two_equal_adds_at_once_one_is_refused(
        self, overwatch_service: OverwatchService, session: AsyncSession
    ) -> None:
        outcomes = await asyncio.gather(
            *(
                overwatch_service.add_target(url=URL, search=None, filters=())
                for _ in range(2)
            ),
            return_exceptions=True,
        )

        assert [type(outcome) for outcome in outcomes] == [
            OverwatchTargetAdded,
            DuplicateTargetError,
        ]
        assert len(await targets(session=session)) == 1

    async def test_a_removed_equal_target_does_not_block(
        self,
        overwatch_service: OverwatchService,
        add_stored_target: AddStoredTarget,
        session: AsyncSession,
    ) -> None:
        await add_stored_target(target=VIDEO_TARGET, is_deleted=True)

        await overwatch_service.add_target(url=URL, search=None, filters=())

        assert [row["is_deleted"] for row in await targets(session=session)] == [
            True,
            False,
        ]

    @pytest.mark.parametrize(
        ("refusal", "expected_error"),
        [
            pytest.param("resolve_target", InvalidScrapeTargetError, id="url"),
            pytest.param("with_filters", FilterFormError, id="filters"),
        ],
    )
    async def test_refused_target_adds_and_queues_nothing(
        self,
        overwatch_service: OverwatchService,
        scraper_mock: MagicMock,
        session: AsyncSession,
        refusal: str,
        expected_error: type[Exception],
    ) -> None:
        getattr(scraper_mock, refusal).side_effect = ScraperError("refused")

        with pytest.raises(expected_error):
            await overwatch_service.add_target(
                url=URL, search=None, filters=[PRICE_MAXIMUM]
            )

        assert await targets(session=session) == []
        assert scan_workers() == []


class TestListTargets:
    async def test_lists_active_targets_oldest_first(
        self, overwatch_service: OverwatchService, add_stored_target: AddStoredTarget
    ) -> None:
        newer = await add_stored_target(
            target=VIDEO_TARGET, created_at=FIXED_NOW + timedelta(hours=1)
        )
        await add_stored_target(target=UNMAPPED_TARGET, is_deleted=True)
        older = await add_stored_target(target=SITE_WIDE_SEARCH_TARGET)

        page = await overwatch_service.list_targets(page_number=1)

        assert [summary.target_id for summary in page.targets] == [older.id, newer.id]
        assert page.page_number == 1
        assert page.page_count == 1

    async def test_second_page_holds_the_rest(
        self, overwatch_service: OverwatchService, add_stored_target: AddStoredTarget
    ) -> None:
        stored = [
            await add_stored_target(
                target=VIDEO_TARGET.model_copy(update={"search": f"card {index}"})
            )
            for index in range(7)
        ]

        page = await overwatch_service.list_targets(page_number=2)

        assert page.page_number == 2
        assert page.page_count == 2
        assert [summary.target_id for summary in page.targets] == [
            stored[5].id,
            stored[6].id,
        ]

    @pytest.mark.parametrize(
        ("asked_page", "expected_page", "expected_searches"),
        [
            (0, 1, ["card 0", "card 1", "card 2", "card 3", "card 4"]),
            (9, 2, ["card 5", "card 6"]),
        ],
    )
    async def test_clamps_the_page(
        self,
        overwatch_service: OverwatchService,
        add_stored_target: AddStoredTarget,
        asked_page: int,
        expected_page: int,
        expected_searches: list[str],
    ) -> None:
        for index in range(7):
            await add_stored_target(
                target=VIDEO_TARGET.model_copy(update={"search": f"card {index}"})
            )

        page = await overwatch_service.list_targets(page_number=asked_page)

        assert page.page_number == expected_page
        assert [summary.search for summary in page.targets] == expected_searches

    async def test_no_targets(self, overwatch_service: OverwatchService) -> None:
        page = await overwatch_service.list_targets(page_number=1)

        assert page.targets == ()
        assert page.page_count == 0
        assert page.page_number == 1

    async def test_name_from_the_product_class_else_from_the_category(
        self, overwatch_service: OverwatchService, add_stored_target: AddStoredTarget
    ) -> None:
        await add_stored_target(target=VIDEO_TARGET)
        await add_stored_target(target=UNMAPPED_TARGET)

        page = await overwatch_service.list_targets(page_number=1)

        assert [
            (summary.category_name, summary.category_path) for summary in page.targets
        ] == [
            ("Video card", "electronics/computers/video"),
            ("Things", "other/things"),
        ]

    @pytest.mark.parametrize(
        ("category_path", "expected_name"),
        [
            ("real-estate/homes/riga-region/all", "Homes / riga region / all"),
            ("electronics", "Electronics"),
            ("", ""),
        ],
    )
    def test_name_of_a_category_without_a_product_class(
        self, category_path: str, expected_name: str
    ) -> None:
        assert (
            category_name(product_class=GenericProduct, category_path=category_path)
            == expected_name
        )

    async def test_target_text_as_stored(
        self, overwatch_service: OverwatchService, add_stored_target: AddStoredTarget
    ) -> None:
        await add_stored_target(
            target=SEARCH_IN_VIDEO_TARGET.model_copy(
                update={"filters": (PRICE_MAXIMUM, CONDITION)}
            )
        )

        [summary] = (await overwatch_service.list_targets(page_number=1)).targets

        assert summary.target_url == SEARCH_IN_VIDEO_TARGET.display_url
        assert summary.search == "rtx 3060"
        assert summary.filter_lines == ("Cena: max 300", "Stāvoklis: lietota")

    async def test_last_scan_and_product_count(
        self,
        overwatch_service: OverwatchService,
        add_stored_target: AddStoredTarget,
        add_stored_scan: AddStoredScan,
        add_stored_product: AddStoredProduct,
        add_stored_snapshot: AddStoredSnapshot,
        add_stored_read: AddStoredRead,
    ) -> None:
        scanned = await add_stored_target(target=VIDEO_TARGET)
        new = await add_stored_target(target=UNMAPPED_TARGET)
        later_finish = FIXED_NOW + timedelta(hours=2)
        first_scan = await add_stored_scan(
            target=scanned, status=ScanStatus.FINISHED, finished_at=FIXED_NOW
        )
        second_scan = await add_stored_scan(
            target=scanned, status=ScanStatus.FAILED, finished_at=later_finish
        )
        await add_stored_scan(target=scanned)
        first_snapshot = await add_stored_snapshot(
            product=await add_stored_product(source_id="a1")
        )
        second_snapshot = await add_stored_snapshot(
            product=await add_stored_product(source_id="b2")
        )
        await add_stored_read(snapshot=first_snapshot, scan=first_scan)
        await add_stored_read(snapshot=first_snapshot, scan=second_scan)
        await add_stored_read(snapshot=second_snapshot, scan=second_scan)

        page = await overwatch_service.list_targets(page_number=1)

        summaries = {summary.target_id: summary for summary in page.targets}
        assert summaries[scanned.id].last_scan_at == later_finish
        assert summaries[scanned.id].product_count == 2
        assert summaries[new.id].last_scan_at is None
        assert summaries[new.id].product_count == 0


class TestRequestScan:
    async def test_queues_a_deep_scan(
        self,
        overwatch_service: OverwatchService,
        add_stored_target: AddStoredTarget,
        target_scan_service_mock: AsyncMock,
    ) -> None:
        target = await add_stored_target(target=VIDEO_TARGET)
        reached = scan_reached(target_scan_service_mock)

        scans_ahead = await overwatch_service.request_scan(target_id=target.id)
        request = await asyncio.wait_for(reached, timeout=1)

        assert scans_ahead == 0
        assert_deep_scan(request=request, target_id=target.id, target=VIDEO_TARGET)

    async def test_refuses_a_second_scan_while_the_first_runs(
        self,
        overwatch_service: OverwatchService,
        add_stored_target: AddStoredTarget,
        target_scan_service_mock: AsyncMock,
    ) -> None:
        target = await add_stored_target(target=VIDEO_TARGET)
        started = asyncio.Event()
        release = asyncio.Event()

        async def held_scan(_scan: ActiveScan, **_: object) -> ScanStatus:
            started.set()
            await release.wait()
            return ScanStatus.FINISHED

        target_scan_service_mock.scan_stored_target.side_effect = held_scan

        await overwatch_service.request_scan(target_id=target.id)
        await asyncio.wait_for(started.wait(), timeout=1)
        with pytest.raises(ScanAlreadyQueuedError):
            await overwatch_service.request_scan(target_id=target.id)
        release.set()

        target_scan_service_mock.scan_stored_target.assert_awaited_once()

    @pytest.mark.parametrize("is_deleted", [True, False], ids=["removed", "unknown"])
    async def test_refuses_a_missing_target(
        self,
        overwatch_service: OverwatchService,
        add_stored_target: AddStoredTarget,
        is_deleted: bool,
    ) -> None:
        removed = await add_stored_target(target=VIDEO_TARGET, is_deleted=True)
        target_id = removed.id if is_deleted else removed.id + 1000

        with pytest.raises(TargetNotFoundError):
            await overwatch_service.request_scan(target_id=target_id)

        assert scan_workers() == []

    async def test_refuses_stored_filters_it_cannot_read(
        self,
        overwatch_service: OverwatchService,
        add_stored_target: AddStoredTarget,
        scan_recorder: AsyncMock,
        session: AsyncSession,
    ) -> None:
        target = await add_stored_target(target=VIDEO_TARGET)
        target.filters = [{"key": "price"}]
        await session.flush()

        with pytest.raises(ValidationError):
            await overwatch_service.request_scan(target_id=target.id)

        scan_recorder.add.assert_not_awaited()


class TestRemoveTarget:
    async def test_of_two_removals_at_once_one_finds_no_target(
        self, overwatch_service: OverwatchService, add_stored_target: AddStoredTarget
    ) -> None:
        target = await add_stored_target(target=VIDEO_TARGET)

        outcomes = await asyncio.gather(
            *(overwatch_service.remove_target(target_id=target.id) for _ in range(2)),
            return_exceptions=True,
        )

        assert [type(outcome) for outcome in outcomes] == [
            type(None),
            TargetNotFoundError,
        ]

    async def test_marks_the_target_removed_and_keeps_its_data(
        self,
        overwatch_service: OverwatchService,
        session: AsyncSession,
        add_stored_target: AddStoredTarget,
        add_stored_scan: AddStoredScan,
        add_stored_product: AddStoredProduct,
        add_stored_snapshot: AddStoredSnapshot,
        add_stored_read: AddStoredRead,
    ) -> None:
        target = await add_stored_target(target=VIDEO_TARGET)
        scan = await add_stored_scan(target=target)
        snapshot = await add_stored_snapshot(
            product=await add_stored_product(source_id="a1")
        )
        await add_stored_read(snapshot=snapshot, scan=scan)

        await overwatch_service.remove_target(target_id=target.id)

        [row] = await targets(session=session)
        assert row["is_deleted"] is True
        assert row["deleted_at"] == FIXED_NOW
        for table in (Scan, StoredProduct, Snapshot, Read):
            assert len(await table_rows(session=session, table=table.__table__)) == 1

    @pytest.mark.parametrize("is_deleted", [True, False], ids=["removed", "unknown"])
    async def test_refuses_a_missing_target(
        self,
        overwatch_service: OverwatchService,
        add_stored_target: AddStoredTarget,
        is_deleted: bool,
    ) -> None:
        removed = await add_stored_target(target=VIDEO_TARGET, is_deleted=True)
        target_id = removed.id if is_deleted else removed.id + 1000

        with pytest.raises(TargetNotFoundError):
            await overwatch_service.remove_target(target_id=target_id)


class TestBuildCsv:
    async def test_latest_snapshot_per_product_whichever_target_wrote_it(
        self,
        overwatch_service: OverwatchService,
        add_stored_target: AddStoredTarget,
        add_stored_scan: AddStoredScan,
        add_stored_product: AddStoredProduct,
        add_stored_snapshot: AddStoredSnapshot,
        add_stored_read: AddStoredRead,
    ) -> None:
        first_target = await add_stored_target(target=VIDEO_TARGET)
        second_target = await add_stored_target(target=SEARCH_IN_VIDEO_TARGET)
        first_scan = await add_stored_scan(target=first_target)
        second_scan = await add_stored_scan(target=second_target)
        shared = await add_stored_product(source_id="shared")
        own = await add_stored_product(source_id="own")
        old_snapshot = await add_stored_snapshot(
            product=shared, title="Old", price=Decimal("200")
        )
        later = FIXED_NOW + timedelta(days=1)
        new_snapshot = await add_stored_snapshot(
            product=shared, title="New", price=Decimal("150"), created_at=later
        )
        own_snapshot = await add_stored_snapshot(product=own, title="Own")
        await add_stored_read(snapshot=old_snapshot, scan=first_scan)
        await add_stored_read(snapshot=own_snapshot, scan=first_scan)
        await add_stored_read(snapshot=new_snapshot, scan=second_scan)

        first_csv = await overwatch_service.build_csv(target_id=first_target.id)
        second_csv = await overwatch_service.build_csv(target_id=second_target.id)

        assert first_csv.csv_file is not None
        assert second_csv.csv_file is not None
        first_rows = csv_rows(first_csv.csv_file)
        assert [(row["source_id"], row["title"]) for row in first_rows] == [
            ("shared", "New"),
            ("own", "Own"),
        ]
        assert first_rows[0]["price"] == "150"
        assert first_rows[0]["scraped_at"] == later.isoformat()
        assert first_rows[1]["scraped_at"] == FIXED_NOW.isoformat()
        assert first_csv.product_count == 2
        assert first_csv.products_left_out == 0
        assert [
            (row["source_id"], row["title"]) for row in csv_rows(second_csv.csv_file)
        ] == [("shared", "New")]

    async def test_typed_columns_for_typed_rows(
        self,
        overwatch_service: OverwatchService,
        add_stored_target: AddStoredTarget,
        add_stored_scan: AddStoredScan,
        add_stored_product: AddStoredProduct,
        add_stored_snapshot: AddStoredSnapshot,
        add_stored_read: AddStoredRead,
    ) -> None:
        target = await add_stored_target(target=VIDEO_TARGET)
        scan = await add_stored_scan(target=target)
        snapshot = await add_stored_snapshot(
            product=await add_stored_product(source_id="a1"),
            raw_fields=[RawField(key="", label="Stāvoklis:", value="lietota")],
        )
        await add_stored_read(snapshot=snapshot, scan=scan)

        result = await overwatch_service.build_csv(target_id=target.id)

        assert result.csv_file is not None
        header, _ = read_csv(result.csv_file.content)
        assert header[-len(VideoCard.typed_field_names()) :] == list(
            VideoCard.typed_field_names()
        )
        assert "Stāvoklis" not in header
        assert result.csv_file.filename == "sslv-video-overwatch-20261129-123015.csv"

    async def test_raw_label_columns_for_generic_rows(
        self,
        overwatch_service: OverwatchService,
        add_stored_target: AddStoredTarget,
        add_stored_scan: AddStoredScan,
        add_stored_product: AddStoredProduct,
        add_stored_snapshot: AddStoredSnapshot,
        add_stored_read: AddStoredRead,
    ) -> None:
        target = await add_stored_target(target=UNMAPPED_TARGET)
        scan = await add_stored_scan(target=target)
        snapshot = await add_stored_snapshot(
            product=await add_stored_product(
                source_id="a1", category_path=UNMAPPED_TARGET.category_path
            ),
            raw_fields=[RawField(key="", label="Stāvoklis:", value="lietota")],
        )
        await add_stored_read(snapshot=snapshot, scan=scan)

        result = await overwatch_service.build_csv(target_id=target.id)

        assert result.csv_file is not None
        [row] = csv_rows(result.csv_file)
        assert row["Stāvoklis"] == "lietota"
        assert "brand" not in row
        assert result.csv_file.filename == "sslv-things-overwatch-20261129-123015.csv"

    async def test_row_of_an_unknown_source_is_left_out(
        self,
        overwatch_service: OverwatchService,
        add_stored_target: AddStoredTarget,
        add_stored_scan: AddStoredScan,
        add_stored_product: AddStoredProduct,
        add_stored_snapshot: AddStoredSnapshot,
        add_stored_read: AddStoredRead,
    ) -> None:
        target = await add_stored_target(target=VIDEO_TARGET)
        scan = await add_stored_scan(target=target)
        known = await add_stored_snapshot(
            product=await add_stored_product(source_id="a1")
        )
        unknown = await add_stored_snapshot(
            product=await add_stored_product(source_id="b2", source=OTHER_SOURCE)
        )
        await add_stored_read(snapshot=known, scan=scan)
        await add_stored_read(snapshot=unknown, scan=scan)

        result = await overwatch_service.build_csv(target_id=target.id)

        assert result.products_left_out == 1
        assert result.product_count == 1
        assert result.csv_file is not None
        assert [row["source_id"] for row in csv_rows(result.csv_file)] == ["a1"]

    async def test_no_file_when_no_row_can_be_typed(
        self,
        overwatch_service: OverwatchService,
        add_stored_target: AddStoredTarget,
        add_stored_scan: AddStoredScan,
        add_stored_product: AddStoredProduct,
        add_stored_snapshot: AddStoredSnapshot,
        add_stored_read: AddStoredRead,
    ) -> None:
        target = await add_stored_target(target=VIDEO_TARGET)
        scan = await add_stored_scan(target=target)
        unknown = await add_stored_snapshot(
            product=await add_stored_product(source_id="b2", source=OTHER_SOURCE)
        )
        await add_stored_read(snapshot=unknown, scan=scan)

        result = await overwatch_service.build_csv(target_id=target.id)

        assert result.csv_file is None
        assert result.products_left_out == 1
        assert result.product_count == 0

    async def test_no_reads_give_no_file(
        self, overwatch_service: OverwatchService, add_stored_target: AddStoredTarget
    ) -> None:
        target = await add_stored_target(target=VIDEO_TARGET)

        result = await overwatch_service.build_csv(target_id=target.id)

        assert result.csv_file is None
        assert result.product_count == 0
        assert result.products_left_out == 0

    async def test_removed_target_is_refused(
        self, overwatch_service: OverwatchService, add_stored_target: AddStoredTarget
    ) -> None:
        target = await add_stored_target(target=VIDEO_TARGET, is_deleted=True)

        with pytest.raises(TargetNotFoundError):
            await overwatch_service.build_csv(target_id=target.id)
