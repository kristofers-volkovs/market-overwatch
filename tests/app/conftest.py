"""Service-test fixtures: services wired to the per-test transactional session factory."""

import asyncio
import csv
import io
from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from datetime import datetime
from decimal import Decimal
from itertools import count
from typing import Any, Self
from unittest.mock import AsyncMock, MagicMock

import pytest
from pytest_mock import MockerFixture
from sqlalchemy import FromClause, select
from sqlalchemy.ext.asyncio import (
    AsyncConnection,
    AsyncSession,
    async_sessionmaker,
)

from src.app import (
    SCAN_WORKER_TASK_NAME_PREFIX,
    ErrorService,
    OverwatchService,
    ScanPool,
    ScanRecorder,
    ScanReportService,
    ScraperRegistry,
    ScrapeService,
    StatusService,
    TargetResolver,
    TargetScanService,
)
from src.app.active_scan import ActiveScan, ScanRequest, ScanWork
from src.app.protocols import ScrapeNotifierProtocol
from src.db import (
    ErrorRepository,
    OverwatchTargetRepository,
    ProductRepository,
    ReadRepository,
    ScanKind,
    ScanRepository,
    ScanStatus,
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
SCANS_END_TIMEOUT_SECONDS = 5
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


class FakeClock:
    """Seconds that pass only when a test says so."""

    def __init__(self) -> None:
        self.seconds = 100.0

    def __call__(self) -> float:
        return self.seconds


def scan_workers() -> list[asyncio.Task[object]]:
    return [
        task
        for task in asyncio.all_tasks()
        if task.get_name().startswith(SCAN_WORKER_TASK_NAME_PREFIX)
    ]


async def wait_for_scans_to_end() -> None:
    """Until no scan is left, those that wait for a worker included."""
    async with asyncio.timeout(SCANS_END_TIMEOUT_SECONDS):
        while True:
            if workers := scan_workers():
                await asyncio.wait(workers)
                continue
            # A worker that has just ended starts the next scan in the loop's next round.
            await asyncio.sleep(0)
            if not scan_workers():
                return


async def scan_nothing(_scan: ActiveScan) -> ScanStatus:
    return ScanStatus.FINISHED


def make_request(
    *,
    target_id: int | None = None,
    target: ScanTarget = TARGET,
    kind: ScanKind = ScanKind.DEEP,
    page_limit: int = 5,
    work: ScanWork = scan_nothing,
) -> ScanRequest:
    return ScanRequest(
        target=target, target_id=target_id, kind=kind, page_limit=page_limit, work=work
    )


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
def session_factory(connection: AsyncConnection) -> async_sessionmaker[AsyncSession]:
    """That of `tests/conftest.py`, one session at a time: scans side by side have only
    the one connection of the test between them."""
    turn = asyncio.Lock()

    class SessionInTurn(AsyncSession):
        async def __aenter__(self) -> Self:
            await turn.acquire()
            return await super().__aenter__()

        async def __aexit__(self, type_: Any, value: Any, traceback: Any) -> None:
            try:
                await super().__aexit__(type_, value, traceback)
            finally:
                turn.release()

    return async_sessionmaker(
        bind=connection,
        class_=SessionInTurn,
        join_transaction_mode="create_savepoint",
        expire_on_commit=False,
    )


@pytest.fixture
async def session(connection: AsyncConnection) -> AsyncIterator[AsyncSession]:
    """For the test itself; it is open all along, so it waits for no turn."""
    async with AsyncSession(
        bind=connection,
        join_transaction_mode="create_savepoint",
        expire_on_commit=False,
    ) as test_session:
        yield test_session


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
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def error_service(session_factory: async_sessionmaker[AsyncSession]) -> ErrorService:
    return ErrorService(
        session_factory=session_factory,
        error_repository=ErrorRepository(),
        now=lambda: FIXED_NOW,
    )


@pytest.fixture
def scan_recorder(
    session_factory: async_sessionmaker[AsyncSession],
    error_service: ErrorService,
    clock: FakeClock,
) -> ScanRecorder:
    """The real one, on the test database and the fixed clocks."""
    return ScanRecorder(
        session_factory=session_factory,
        scan_repository=ScanRepository(),
        error_service=error_service,
        now=lambda: FIXED_NOW,
        monotonic=clock,
    )


@pytest.fixture
def scan_recorder_mock(mocker: MockerFixture) -> AsyncMock:
    """Stores nothing, for tests of who asks for scans; override `scan_recorder` with it."""
    scan_ids = count(1)

    async def add(request: ScanRequest) -> ActiveScan:
        return ActiveScan(
            scan_id=next(scan_ids), request=request, monotonic=lambda: 0.0
        )

    mock: AsyncMock = mocker.AsyncMock(spec=ScanRecorder)
    mock.add.side_effect = add
    return mock


@pytest.fixture
async def scan_pool(
    scan_recorder: ScanRecorder, session_factory: async_sessionmaker[AsyncSession]
) -> AsyncIterator[ScanPool]:
    """The real pool, closed at teardown."""
    pool = ScanPool(recorder=scan_recorder)
    yield pool
    # In a turn of its own: a query cancelled halfway would break the shared connection.
    async with session_factory():
        await pool.close()


@pytest.fixture
def scan_report_service(
    scan_pool: ScanPool,
    session_factory: async_sessionmaker[AsyncSession],
    scraper_registry: ScraperRegistry,
) -> ScanReportService:
    return ScanReportService(
        scan_pool=scan_pool,
        session_factory=session_factory,
        scan_repository=ScanRepository(),
        scraper_registry=scraper_registry,
    )


@pytest.fixture
def target_resolver(scraper_mock: MagicMock) -> TargetResolver:
    return TargetResolver(scraper=scraper_mock)


@pytest.fixture
def scrape_service(
    scraper_mock: MagicMock,
    scraper_registry: ScraperRegistry,
    target_resolver: TargetResolver,
    scan_pool: ScanPool,
    scan_recorder: ScanRecorder,
    notifier_mock: AsyncMock,
) -> ScrapeService:
    """ScrapeService on the mocks and the real pool."""
    return ScrapeService(
        scraper=scraper_mock,
        scraper_registry=scraper_registry,
        target_resolver=target_resolver,
        scan_pool=scan_pool,
        recorder=scan_recorder,
        notifier=notifier_mock,
        request_delay_seconds=REQUEST_DELAY_SECONDS,
        now=lambda: FIXED_NOW,
    )


@pytest.fixture
def target_scan_service(
    session_factory: async_sessionmaker[AsyncSession],
    scraper_mock: MagicMock,
    scan_recorder: ScanRecorder,
) -> TargetScanService:
    """TargetScanService on real repositories and the fixed clock."""
    return TargetScanService(
        session_factory=session_factory,
        scraper=scraper_mock,
        target_repository=OverwatchTargetRepository(),
        product_repository=ProductRepository(),
        snapshot_repository=SnapshotRepository(),
        read_repository=ReadRepository(),
        recorder=scan_recorder,
        now=lambda: FIXED_NOW,
    )


@pytest.fixture
def target_scan_service_mock(mocker: MockerFixture) -> AsyncMock:
    """A scan service that scans nothing; the real one is `target_scan_service`."""
    mock: AsyncMock = mocker.AsyncMock(spec=TargetScanService)
    mock.scan_stored_target.return_value = ScanStatus.FINISHED
    return mock


@pytest.fixture
def overwatch_service(
    session_factory: async_sessionmaker[AsyncSession],
    target_resolver: TargetResolver,
    scan_pool: ScanPool,
    error_service: ErrorService,
    target_scan_service_mock: AsyncMock,
    scraper_registry: ScraperRegistry,
) -> OverwatchService:
    """OverwatchService on real repositories, the real pool and a scan service that scans nothing."""
    return OverwatchService(
        session_factory=session_factory,
        target_resolver=target_resolver,
        scan_pool=scan_pool,
        target_scan_service=target_scan_service_mock,
        scraper_registry=scraper_registry,
        target_repository=OverwatchTargetRepository(),
        product_repository=ProductRepository(),
        snapshot_repository=SnapshotRepository(),
        scan_repository=ScanRepository(),
        error_service=error_service,
        now=lambda: FIXED_NOW,
    )
