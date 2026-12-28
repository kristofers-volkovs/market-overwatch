"""Service-test fixtures: services wired to the per-test transactional session factory."""

import asyncio
import csv
import io
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator, Sequence
from datetime import datetime
from decimal import Decimal
from itertools import count
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import pytest
from pytest_mock import MockerFixture
from sqlalchemy import FromClause, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.app import (
    SCAN_QUEUE_TASK_NAME,
    OverwatchService,
    ScanQueue,
    ScraperRegistry,
    ScrapeService,
    StatusService,
    TargetResolver,
    TargetScanService,
)
from src.app.protocols import ScrapeNotifierProtocol
from src.db import (
    OverwatchTargetRepository,
    ProductRepository,
    ReadRepository,
    ScanRepository,
    SnapshotRepository,
)
from src.products import (
    FilterValue,
    GenericProduct,
    ListingRow,
    Product,
    RawField,
    ScrapedProduct,
)
from src.scrapers.protocols import ListingPage, ScanTarget, ScraperProtocol
from tests.conftest import FIXED_NOW, TARGET

REQUEST_DELAY_SECONDS = 2.0
MONOTONIC_STEP_SECONDS = 7.5
SITE_WIDE_SEARCH_TARGET = ScanTarget(
    source="sslv",
    category_path="",
    display_url="https://www.ss.lv/lv/",
    search="rtx 3060",
    payload={},
)

type ServePages = Callable[..., None]
type WaitForNotification = Callable[[], Awaitable[None]]


def make_row(*, source_id: str) -> ListingRow:
    return ListingRow(
        source="sslv",
        source_id=source_id,
        url=f"https://www.ss.lv/msg/lv/electronics/computers/video/{source_id}.html",
        title=f"Card {source_id}",
        price=Decimal("100"),
        currency="EUR",
        row_fields=(RawField(key="", label="Modelis:", value=source_id),),
    )


def make_page(
    *,
    page_number: int,
    source_ids: Sequence[str] = (),
    rows: Sequence[ListingRow] = (),
    skipped_rows: dict[str, int] | None = None,
) -> ListingPage:
    """Rows built from `source_ids`, then the given `rows`."""
    return ListingPage(
        page_number=page_number,
        total_pages=page_number,
        rows=(
            *(make_row(source_id=source_id) for source_id in source_ids),
            *rows,
        ),
        skipped_rows=skipped_rows or {},
    )


async def product_from_row(*, row: ListingRow, scraped_at: datetime) -> ScrapedProduct:
    return ScrapedProduct(
        source=row.source,
        source_id=row.source_id,
        url=row.url,
        category_path=TARGET.category_path,
        title=row.title,
        description=f"Description of {row.source_id}.\nSecond line.",
        price=row.price,
        currency=row.currency,
        raw_fields=row.row_fields,
        scraped_at=scraped_at,
    )


def queue_tasks() -> list[asyncio.Task[object]]:
    return [
        task for task in asyncio.all_tasks() if task.get_name() == SCAN_QUEUE_TASK_NAME
    ]


async def wait_for_queue_to_end() -> None:
    [task] = queue_tasks()
    await asyncio.wait_for(task, timeout=1)


async def table_rows(
    *, session: AsyncSession, table: FromClause
) -> list[dict[str, Any]]:
    """Every row of `table` by id, read by SQL past the session's identity map."""
    result = await session.execute(select(table).order_by(table.c.id))
    return [dict(row._mapping) for row in result]


def read_csv(content: bytes) -> tuple[list[str], list[dict[str, str]]]:
    """The header, then each row by column."""
    reader = csv.DictReader(io.StringIO(content.decode("utf-8"), newline=""))
    rows = list(reader)
    return list(reader.fieldnames or []), rows


def generic_product(*, scraped: ScrapedProduct) -> Product:
    return GenericProduct.model_validate(scraped.model_dump())


def target_with_filters(
    *, target: ScanTarget, filters: Sequence[FilterValue]
) -> ScanTarget:
    if not filters:
        return target
    return target.model_copy(update={"filters": tuple(filters)})


@pytest.fixture
def status_service(session_factory: async_sessionmaker[AsyncSession]) -> StatusService:
    """StatusService on the test database, inside the test's rolled-back transaction."""
    return StatusService(session_factory=session_factory)


@pytest.fixture
def scraper_mock(mocker: MockerFixture) -> MagicMock:
    """Scraper resolving to TARGET, setting filters, building generic products from rows, no pages by default."""
    mock: MagicMock = mocker.MagicMock(spec=ScraperProtocol)
    mock.source = "sslv"
    mock.resolve_target.return_value = TARGET
    mock.read_filter_fields.return_value = ()
    mock.with_filters.side_effect = target_with_filters
    fetch_product: AsyncMock = mocker.AsyncMock(side_effect=product_from_row)
    mock.fetch_product = fetch_product
    mock.to_product.side_effect = generic_product
    return mock


@pytest.fixture
def scraper_registry(scraper_mock: MagicMock) -> ScraperRegistry:
    return ScraperRegistry(scrapers=[scraper_mock])


@pytest.fixture
def notification_received() -> asyncio.Event:
    return asyncio.Event()


@pytest.fixture
def notifier_mock(
    mocker: MockerFixture, notification_received: asyncio.Event
) -> AsyncMock:
    """Notifier whose calls set `notification_received`, so tests can await the background task."""

    async def record_finished(**_: object) -> None:
        notification_received.set()

    async def record_failed(**_: object) -> None:
        notification_received.set()

    mock: AsyncMock = mocker.AsyncMock(spec=ScrapeNotifierProtocol)
    mock.scrape_finished.side_effect = record_finished
    mock.scrape_failed.side_effect = record_failed
    return mock


@pytest.fixture
def wait_for_notification(notification_received: asyncio.Event) -> WaitForNotification:
    """Wait (at most 1 s) for the next notifier call, then re-arm."""

    async def wait() -> None:
        await asyncio.wait_for(notification_received.wait(), timeout=1)
        notification_received.clear()

    return wait


@pytest.fixture
def serve_pages(scraper_mock: MagicMock) -> ServePages:
    """Make `list_pages` yield the given pages, then optionally raise `error`."""

    def serve(*, pages: Sequence[ListingPage], error: Exception | None = None) -> None:
        async def listing(**_: object) -> AsyncIterator[ListingPage]:
            for page in pages:
                yield page
            if error is not None:
                raise error

        scraper_mock.list_pages.side_effect = listing

    serve(pages=[])
    return serve


@pytest.fixture
async def scan_queue() -> AsyncIterator[ScanQueue]:
    """The one-at-a-time queue, closed at teardown."""
    queue = ScanQueue()
    yield queue
    await queue.close()


@pytest.fixture
def target_resolver(scraper_mock: MagicMock) -> TargetResolver:
    return TargetResolver(scraper=scraper_mock)


@pytest.fixture
def scrape_service(
    scraper_mock: MagicMock,
    scraper_registry: ScraperRegistry,
    target_resolver: TargetResolver,
    scan_queue: ScanQueue,
    notifier_mock: AsyncMock,
) -> ScrapeService:
    """ScrapeService on the mocks and fixed clock; its queue is closed at teardown."""
    monotonic_values: Iterator[float] = count(start=100.0, step=MONOTONIC_STEP_SECONDS)
    return ScrapeService(
        scraper=scraper_mock,
        scraper_registry=scraper_registry,
        target_resolver=target_resolver,
        scan_queue=scan_queue,
        notifier=notifier_mock,
        request_delay_seconds=REQUEST_DELAY_SECONDS,
        now=lambda: FIXED_NOW,
        monotonic=lambda: next(monotonic_values),
    )


@pytest.fixture
def target_scan_service(
    session_factory: async_sessionmaker[AsyncSession], scraper_mock: MagicMock
) -> TargetScanService:
    """TargetScanService on real repositories and the fixed clock."""
    monotonic_values: Iterator[float] = count(start=100.0, step=MONOTONIC_STEP_SECONDS)
    return TargetScanService(
        session_factory=session_factory,
        scraper=scraper_mock,
        target_repository=OverwatchTargetRepository(),
        product_repository=ProductRepository(),
        snapshot_repository=SnapshotRepository(),
        read_repository=ReadRepository(),
        scan_repository=ScanRepository(),
        now=lambda: FIXED_NOW,
        monotonic=lambda: next(monotonic_values),
    )


@pytest.fixture
def target_scan_service_mock(mocker: MockerFixture) -> AsyncMock:
    """A scan service that scans nothing; the real one is `target_scan_service`."""
    mock: AsyncMock = mocker.AsyncMock(spec=TargetScanService)
    return mock


@pytest.fixture
def overwatch_service(
    session_factory: async_sessionmaker[AsyncSession],
    target_resolver: TargetResolver,
    scan_queue: ScanQueue,
    target_scan_service_mock: AsyncMock,
    scraper_registry: ScraperRegistry,
) -> OverwatchService:
    """OverwatchService on real repositories, a real queue and a scan service that scans nothing."""
    return OverwatchService(
        session_factory=session_factory,
        target_resolver=target_resolver,
        scan_queue=scan_queue,
        target_scan_service=target_scan_service_mock,
        scraper_registry=scraper_registry,
        target_repository=OverwatchTargetRepository(),
        product_repository=ProductRepository(),
        snapshot_repository=SnapshotRepository(),
        scan_repository=ScanRepository(),
        now=lambda: FIXED_NOW,
    )
