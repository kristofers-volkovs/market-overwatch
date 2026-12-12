"""Service-test fixtures: services wired to the per-test transactional session factory."""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator, Sequence
from datetime import UTC, datetime
from decimal import Decimal
from itertools import count
from unittest.mock import AsyncMock, MagicMock

import pytest
from pytest_mock import MockerFixture
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.app import (
    ScanQueue,
    ScraperRegistry,
    ScrapeService,
    StatusService,
    TargetResolver,
    TargetScanService,
)
from src.app.protocols import ScrapeNotifierProtocol
from src.db import (
    OverwatchTarget,
    OverwatchTargetRepository,
    ProductRepository,
    ReadRepository,
    ScanRepository,
    SnapshotRepository,
)
from src.db.repositories.protocols import ProductRepositoryProtocol
from src.products import (
    FilterValue,
    GenericProduct,
    ListingRow,
    Product,
    RawField,
    ScrapedProduct,
)
from src.scrapers.protocols import ListingPage, ScanTarget, ScraperProtocol

FIXED_NOW = datetime(2026, 11, 29, 12, 30, 15, tzinfo=UTC)
REQUEST_DELAY_SECONDS = 2.0
MONOTONIC_STEP_SECONDS = 7.5
TARGET = ScanTarget(
    source="sslv",
    category_path="electronics/computers/video",
    display_url="https://www.ss.lv/lv/electronics/computers/video/sell/",
    payload={},
)
SITE_WIDE_SEARCH_TARGET = ScanTarget(
    source="sslv",
    category_path="",
    display_url="https://www.ss.lv/lv/",
    search="rtx 3060",
    payload={},
)

type ServePages = Callable[..., None]
type WaitForNotification = Callable[[], Awaitable[None]]
type AddStoredTarget = Callable[..., Awaitable[OverwatchTarget]]
type BuildTargetScanService = Callable[..., TargetScanService]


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
    source_ids: Sequence[str],
    skipped_rows: dict[str, int] | None = None,
) -> ListingPage:
    return ListingPage(
        page_number=page_number,
        total_pages=page_number,
        rows=tuple(make_row(source_id=source_id) for source_id in source_ids),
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
    mock.describe_filters.return_value = []
    mock.with_filters.side_effect = target_with_filters
    fetch_product: AsyncMock = mocker.AsyncMock(side_effect=product_from_row)
    mock.fetch_product = fetch_product
    mock.to_product.side_effect = generic_product
    mock.product_class.return_value = GenericProduct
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
def add_stored_target(session: AsyncSession) -> AddStoredTarget:
    """Store a target built from a `ScanTarget` (TARGET by default) and flush."""

    async def add(
        *, target: ScanTarget = TARGET, is_deleted: bool = False
    ) -> OverwatchTarget:
        stored = OverwatchTarget(
            source=target.source,
            category_path=target.category_path,
            display_url=target.display_url,
            search=target.search,
            filters=[filter_value.model_dump() for filter_value in target.filters],
            payload=dict(target.payload),
            created_at=FIXED_NOW,
            is_deleted=is_deleted,
            deleted_at=FIXED_NOW if is_deleted else None,
        )
        session.add(stored)
        await session.flush()
        return stored

    return add


@pytest.fixture
def build_target_scan_service(
    session_factory: async_sessionmaker[AsyncSession], scraper_mock: MagicMock
) -> BuildTargetScanService:
    """TargetScanService on real repositories and the fixed clock; the product repository may be replaced."""

    def build(
        *, product_repository: ProductRepositoryProtocol | None = None
    ) -> TargetScanService:
        monotonic_values: Iterator[float] = count(
            start=100.0, step=MONOTONIC_STEP_SECONDS
        )
        return TargetScanService(
            session_factory=session_factory,
            scraper=scraper_mock,
            target_repository=OverwatchTargetRepository(),
            product_repository=product_repository or ProductRepository(),
            snapshot_repository=SnapshotRepository(),
            read_repository=ReadRepository(),
            scan_repository=ScanRepository(),
            now=lambda: FIXED_NOW,
            monotonic=lambda: next(monotonic_values),
        )

    return build


@pytest.fixture
def target_scan_service(
    build_target_scan_service: BuildTargetScanService,
) -> TargetScanService:
    return build_target_scan_service()
