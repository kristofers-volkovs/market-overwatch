"""Composition root: the only module that wires every package together."""

import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass

import httpx
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.app import (
    SECONDS_BETWEEN_SCHEDULER_WAKES,
    ErrorService,
    LogCleaner,
    LogWriter,
    OverwatchService,
    ScanPool,
    ScanRecorder,
    ScanReportService,
    ScanScheduler,
    ScraperRegistry,
    ScrapeService,
    SettingsService,
    StatusService,
    TargetResolver,
    TargetScanService,
)
from src.configs import Settings, error_context
from src.db import (
    ErrorRepository,
    LogRepository,
    OverwatchTargetRepository,
    ProductRepository,
    ReadRepository,
    ScanRepository,
    SettingRepository,
    SnapshotRepository,
    build_engine,
    build_session_factory,
    run_migrations,
    wait_for_database,
)
from src.discord_bot import ChannelNotifier, OverwatchBot, build_bot
from src.scrapers.sslv import SslvClient, SslvScraper
from src.scrapers.sslv.protocols import SslvClientProtocol

logger = logging.getLogger(__name__)

SSLV_HTTP_TIMEOUT = httpx.Timeout(30.0, connect=10.0)


@dataclass(frozen=True, slots=True, kw_only=True)
class App:
    """Long-lived objects that the entry point needs after wiring."""

    bot: OverwatchBot
    settings: Settings
    sslv_client: SslvClientProtocol


def build_http_client(
    *, settings: Settings, transport: httpx.AsyncBaseTransport | None = None
) -> httpx.AsyncClient:
    """The ss.lv HTTP client. Owned (and closed) by build_app.

    `transport` replaces the network, so scenarios can stand in for ss.lv.
    """
    return httpx.AsyncClient(
        transport=transport,
        headers={
            "User-Agent": settings.SSLV_USER_AGENT,
            "Accept": "text/html",
            "Accept-Encoding": "gzip",
        },
        follow_redirects=False,
        timeout=SSLV_HTTP_TIMEOUT,
    )


async def load_settings_service(
    *, session_factory: async_sessionmaker[AsyncSession]
) -> SettingsService:
    """The settings the owner changes from Discord, their stored values read."""
    with error_context("loading the owner's settings"):
        settings_service = SettingsService(
            session_factory=session_factory, setting_repository=SettingRepository()
        )
        await settings_service.load()
        return settings_service


@asynccontextmanager
async def open_database(
    *, settings: Settings
) -> AsyncGenerator[async_sessionmaker[AsyncSession]]:
    """Sessions on the migrated database; the engine is disposed on exit."""
    with error_context("building database engine"):
        engine = build_engine(settings=settings)
    try:
        with error_context("waiting for PostgreSQL"):
            await wait_for_database(engine=engine)
        with error_context("applying database migrations"):
            await run_migrations(engine=engine)
        with error_context("building session factory"):
            session_factory = build_session_factory(engine=engine)
        yield session_factory
    finally:
        await engine.dispose()


@asynccontextmanager
async def build_app(
    *,
    settings: Settings,
    sslv_transport: httpx.AsyncBaseTransport | None = None,
    seconds_between_scheduler_wakes: float = SECONDS_BETWEEN_SCHEDULER_WAKES,
) -> AsyncGenerator[App]:
    """Wire the whole application; close the HTTP client, save the last log lines and
    dispose the engine on exit.

    Scenarios replace the network under ss.lv, and make the scheduler wake sooner.
    """
    async with open_database(settings=settings) as session_factory:
        log_repository = LogRepository()
        log_writer = LogWriter(
            session_factory=session_factory, log_repository=log_repository
        )
        with error_context("building ss.lv HTTP client"):
            http_client = build_http_client(settings=settings, transport=sslv_transport)
        # The log is written last, when nothing is left that could add to it.
        async with log_writer.running(), http_client:
            with error_context("building ss.lv client"):
                sslv_client = SslvClient(
                    http_client=http_client,
                    min_delay_seconds=settings.SSLV_REQUEST_DELAY_SECONDS,
                )
            with error_context("building ss.lv scraper"):
                scraper = SslvScraper(client=sslv_client)
            with error_context("building scan pool"):
                scan_repository = ScanRepository()
                error_service = ErrorService(
                    session_factory=session_factory, error_repository=ErrorRepository()
                )
                scan_recorder = ScanRecorder(
                    session_factory=session_factory,
                    scan_repository=scan_repository,
                    error_service=error_service,
                )
                scan_pool = ScanPool(recorder=scan_recorder)
            with error_context("marking interrupted scans"):
                await scan_recorder.interrupt_unended()
            settings_service = await load_settings_service(
                session_factory=session_factory
            )
            with error_context("building services"):
                scraper_registry = ScraperRegistry(scrapers=[scraper])
                target_resolver = TargetResolver(scraper=scraper)
                target_repository = OverwatchTargetRepository()
                product_repository = ProductRepository()
                snapshot_repository = SnapshotRepository()
                target_scan_service = TargetScanService(
                    session_factory=session_factory,
                    scraper=scraper,
                    target_repository=target_repository,
                    product_repository=product_repository,
                    snapshot_repository=snapshot_repository,
                    read_repository=ReadRepository(),
                    recorder=scan_recorder,
                )
                overwatch_service = OverwatchService(
                    session_factory=session_factory,
                    target_resolver=target_resolver,
                    scan_pool=scan_pool,
                    target_scan_service=target_scan_service,
                    scraper_registry=scraper_registry,
                    target_repository=target_repository,
                    product_repository=product_repository,
                    snapshot_repository=snapshot_repository,
                    scan_repository=scan_repository,
                    error_service=error_service,
                )
                status_service = StatusService(session_factory=session_factory)
                scrape_notifier = ChannelNotifier()
                scrape_service = ScrapeService(
                    scraper=scraper,
                    scraper_registry=scraper_registry,
                    target_resolver=target_resolver,
                    scan_pool=scan_pool,
                    recorder=scan_recorder,
                    notifier=scrape_notifier,
                    request_delay_seconds=settings.SSLV_REQUEST_DELAY_SECONDS,
                )
                scan_report_service = ScanReportService(
                    scan_pool=scan_pool,
                    session_factory=session_factory,
                    scan_repository=scan_repository,
                    scraper_registry=scraper_registry,
                )
                scan_scheduler = ScanScheduler(
                    session_factory=session_factory,
                    settings_service=settings_service,
                    scan_pool=scan_pool,
                    target_scan_service=target_scan_service,
                    target_repository=target_repository,
                    scan_repository=scan_repository,
                    error_service=error_service,
                    seconds_between_wakes=seconds_between_scheduler_wakes,
                )
                log_cleaner = LogCleaner(
                    session_factory=session_factory,
                    settings_service=settings_service,
                    log_repository=log_repository,
                    error_service=error_service,
                )
            try:
                with error_context("building Discord bot"):
                    bot = build_bot(
                        status_service=status_service,
                        scrape_service=scrape_service,
                        overwatch_service=overwatch_service,
                        scan_report_service=scan_report_service,
                        settings_service=settings_service,
                        error_service=error_service,
                        scrape_notifier=scrape_notifier,
                        guild_id=settings.DISCORD_GUILD_ID,
                    )
                logger.info("Application wired")
                # Inside the pool's lifetime: a closed pool takes no scan.
                async with scan_scheduler.running(), log_cleaner.running():
                    yield App(bot=bot, settings=settings, sslv_client=sslv_client)
            finally:
                # Running scans still use the HTTP client closed right after.
                await scan_pool.close()
