"""Database fixtures: the throwaway test database, per-test rollback, row builders.

`settings` and `head_revision` come from the repository-root `conftest.py`.
"""

from collections.abc import AsyncIterator, Awaitable, Callable, Sequence
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import (
    AsyncConnection,
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from src.configs import Settings
from src.db import (
    OverwatchTarget,
    Read,
    Scan,
    ScanKind,
    ScanStatus,
    Snapshot,
    StoredProduct,
    run_migrations,
)
from src.products import RawField
from src.scrapers.protocols import ScanTarget

MAINTENANCE_DATABASE_NAME = "postgres"
FIXED_NOW = datetime(2026, 11, 29, 12, 30, 15, tzinfo=UTC)
TARGET = ScanTarget(
    source="sslv",
    category_path="electronics/computers/video",
    display_url="https://www.ss.lv/lv/electronics/computers/video/sell/",
    payload={},
)

type AddStoredTarget = Callable[..., Awaitable[OverwatchTarget]]
type AddStoredProduct = Callable[..., Awaitable[StoredProduct]]
type AddStoredSnapshot = Callable[..., Awaitable[Snapshot]]
type AddStoredScan = Callable[..., Awaitable[Scan]]
type AddStoredRead = Callable[..., Awaitable[Read]]


@pytest.fixture(scope="session")
async def engine(settings: Settings) -> AsyncIterator[AsyncEngine]:
    """Create, migrate and finally drop `market_overwatch_test`; yield an engine bound to it."""
    test_database_name = settings.POSTGRES_DB
    drop_test_database = f'DROP DATABASE IF EXISTS "{test_database_name}" WITH (FORCE)'
    create_test_database = f'CREATE DATABASE "{test_database_name}"'
    maintenance_engine = create_async_engine(
        settings.database_url(database=MAINTENANCE_DATABASE_NAME),
        # CREATE/DROP DATABASE cannot run inside a transaction.
        isolation_level="AUTOCOMMIT",
        poolclass=NullPool,
    )
    try:
        async with maintenance_engine.connect() as maintenance:
            await maintenance.execute(text(drop_test_database))
            await maintenance.execute(text(create_test_database))
    except Exception as exc:
        await maintenance_engine.dispose()
        pytest.fail(
            f"Cannot prepare test database {test_database_name!r} on "
            f"{settings.POSTGRES_HOST}:{settings.POSTGRES_PORT}: "
            f"{type(exc).__name__}: {exc}\n"
            "Is PostgreSQL running? Start it with `make run-db` "
            "(`make test` does this for you). Check POSTGRES_* in .env.",
            pytrace=False,
        )

    # NullPool: no pooled connection outlives its test or blocks the final DROP.
    test_engine = create_async_engine(settings.database_url(), poolclass=NullPool)
    try:
        await run_migrations(engine=test_engine)
        yield test_engine
    finally:
        await test_engine.dispose()
        async with maintenance_engine.connect() as maintenance:
            await maintenance.execute(text(drop_test_database))
        await maintenance_engine.dispose()


@pytest.fixture
async def connection(engine: AsyncEngine) -> AsyncIterator[AsyncConnection]:
    """One connection per test inside an outer transaction that is always rolled back."""
    async with engine.connect() as test_connection:
        outer_transaction = await test_connection.begin()
        try:
            yield test_connection
        finally:
            if outer_transaction.is_active:
                await outer_transaction.rollback()


@pytest.fixture
def session_factory(connection: AsyncConnection) -> async_sessionmaker[AsyncSession]:
    """Session factory for services; `commit()` only releases a savepoint."""
    return async_sessionmaker(
        bind=connection,
        join_transaction_mode="create_savepoint",
        expire_on_commit=False,
    )


@pytest.fixture
async def session(
    session_factory: async_sessionmaker[AsyncSession],
) -> AsyncIterator[AsyncSession]:
    """A session for direct use in a test (seeding rows, asserting on the database)."""
    async with session_factory() as test_session:
        yield test_session


@pytest.fixture
def add_stored_target(session: AsyncSession) -> AddStoredTarget:
    """Store a target built from a `ScanTarget` (TARGET by default) and flush."""

    async def add(
        *,
        target: ScanTarget = TARGET,
        is_deleted: bool = False,
        created_at: datetime = FIXED_NOW,
    ) -> OverwatchTarget:
        stored = OverwatchTarget(
            source=target.source,
            category_path=target.category_path,
            display_url=target.display_url,
            search=target.search,
            filters=[filter_value.model_dump() for filter_value in target.filters],
            payload=dict(target.payload),
            created_at=created_at,
            is_deleted=is_deleted,
            deleted_at=FIXED_NOW if is_deleted else None,
        )
        session.add(stored)
        await session.flush()
        return stored

    return add


@pytest.fixture
def add_stored_product(session: AsyncSession) -> AddStoredProduct:
    """Store a product of TARGET's category by default and flush."""

    async def add(
        *,
        source_id: str = "abc123",
        source: str = "sslv",
        category_path: str = TARGET.category_path,
    ) -> StoredProduct:
        product = StoredProduct(
            source=source,
            source_id=source_id,
            url=f"https://www.ss.lv/msg/lv/{category_path}/{source_id}.html",
            category_path=category_path,
            first_seen_at=FIXED_NOW,
        )
        session.add(product)
        await session.flush()
        return product

    return add


@pytest.fixture
def add_stored_snapshot(session: AsyncSession) -> AddStoredSnapshot:
    async def add(
        *,
        product: StoredProduct,
        title: str = "Card",
        price: Decimal = Decimal("100"),
        raw_fields: Sequence[RawField] = (),
        created_at: datetime = FIXED_NOW,
    ) -> Snapshot:
        snapshot = Snapshot(
            product_id=product.id,
            title=title,
            description=f"Description of {product.source_id}.",
            price=price,
            currency="EUR",
            raw_fields=[raw_field.model_dump() for raw_field in raw_fields],
            row_fields=[],
            created_at=created_at,
        )
        session.add(snapshot)
        await session.flush()
        return snapshot

    return add


@pytest.fixture
def add_stored_scan(session: AsyncSession) -> AddStoredScan:
    """Store a deep scan of `target` (None: a scan of no target), running by default, and flush."""

    async def add(
        *,
        target: OverwatchTarget | None,
        status: ScanStatus = ScanStatus.RUNNING,
        finished_at: datetime | None = None,
    ) -> Scan:
        scan = Scan(
            target_id=None if target is None else target.id,
            kind=ScanKind.DEEP,
            status=status,
            stats={},
            started_at=FIXED_NOW,
            finished_at=finished_at,
        )
        session.add(scan)
        await session.flush()
        return scan

    return add


@pytest.fixture
def add_stored_read(session: AsyncSession) -> AddStoredRead:
    async def add(*, snapshot: Snapshot, scan: Scan) -> Read:
        read = Read(
            product_id=snapshot.product_id,
            snapshot_id=snapshot.id,
            scan_id=scan.id,
            read_at=FIXED_NOW,
        )
        session.add(read)
        await session.flush()
        return read

    return add
