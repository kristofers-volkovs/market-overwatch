"""Watched targets: add, list, scan now, remove, and a target's CSV from stored snapshots."""

import asyncio
import logging
from collections.abc import Callable, Sequence
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.app.clock import utc_now
from src.app.csv_export import build_products_csv
from src.app.dto import (
    FilterForm,
    OverwatchTargetAdded,
    OverwatchTargetPage,
    OverwatchTargetSummary,
    TargetCsv,
)
from src.app.error_service import ErrorService
from src.app.exceptions import (
    DuplicateTargetError,
    ScanAlreadyQueuedError,
    TargetNotFoundError,
)
from src.app.paging import page_position
from src.app.scan_label import describe_label, scan_label
from src.app.scan_pool import ScanPool
from src.app.scraper_registry import ScraperRegistry
from src.app.stored_rows import scan_target_from_stored, scraped_from_stored
from src.app.target_resolver import TargetResolver
from src.app.target_scan_service import TargetScanService, target_scan_request
from src.app.target_text import filter_lines
from src.configs import error_context
from src.db import OverwatchTarget, ScanKind
from src.db.repositories.protocols import (
    OverwatchTargetRepositoryProtocol,
    ProductRepositoryProtocol,
    ScanRepositoryProtocol,
    SnapshotRepositoryProtocol,
)
from src.products import FilterValue, Product
from src.scrapers.protocols import ScanTarget

logger = logging.getLogger(__name__)

TARGETS_PER_PAGE = 5


def comparable_filters(
    *, target: ScanTarget
) -> set[tuple[str, str | None, str | None, str | None]]:
    return {
        (
            filter_value.key,
            filter_value.minimum,
            filter_value.maximum,
            filter_value.value,
        )
        for filter_value in target.filters
    }


def is_same_target(*, first: ScanTarget, second: ScanTarget) -> bool:
    """Same source, payload, search and filter values; a filter's label and display are left out."""
    return (
        first.source == second.source
        and first.payload == second.payload
        and first.search == second.search
        and comparable_filters(target=first) == comparable_filters(target=second)
    )


class OverwatchService:
    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        target_resolver: TargetResolver,
        scan_pool: ScanPool,
        target_scan_service: TargetScanService,
        scraper_registry: ScraperRegistry,
        target_repository: OverwatchTargetRepositoryProtocol,
        product_repository: ProductRepositoryProtocol,
        snapshot_repository: SnapshotRepositoryProtocol,
        scan_repository: ScanRepositoryProtocol,
        error_service: ErrorService,
        now: Callable[[], datetime] = utc_now,
    ) -> None:
        self.__session_factory = session_factory
        self.__target_resolver = target_resolver
        self.__scan_pool = scan_pool
        self.__target_scan_service = target_scan_service
        self.__scraper_registry = scraper_registry
        self.__target_repository = target_repository
        self.__product_repository = product_repository
        self.__snapshot_repository = snapshot_repository
        self.__scan_repository = scan_repository
        self.__error_service = error_service
        self.__now = now
        # Two adds at once would both find no equal target; two removes would both delete.
        self.__changing_targets = asyncio.Lock()

    async def read_filter_form(
        self, *, url: str | None, search: str | None
    ) -> FilterForm:
        """The filters the target offers; none for a search."""
        return await self.__target_resolver.read_filter_form(url=url, search=search)

    async def add_target(
        self,
        *,
        url: str | None,
        search: str | None,
        filters: Sequence[FilterValue],
    ) -> OverwatchTargetAdded:
        """Store the target unless an equal one is watched, then queue a deep scan of it."""
        target = self.__target_resolver.resolve(url=url, search=search, filters=filters)
        async with self.__changing_targets, self.__session_factory() as session:
            active_targets = await self.__target_repository.list_active(session=session)
            if any(
                is_same_target(
                    first=target, second=scan_target_from_stored(target=stored)
                )
                for stored in active_targets
            ):
                raise DuplicateTargetError(
                    f"{target.display_url} with these search words and filters is already watched"
                )
            added_target = await self.__target_repository.add(
                session=session,
                instance=OverwatchTarget(
                    source=target.source,
                    category_path=target.category_path,
                    display_url=target.display_url,
                    search=target.search,
                    filters=[
                        filter_value.model_dump() for filter_value in target.filters
                    ],
                    payload=dict(target.payload),
                    created_at=self.__now(),
                    is_deleted=False,
                    deleted_at=None,
                ),
            )
            await session.commit()
            target_id = added_target.id
        logger.info(
            "Overwatch target added: target_id=%d target=%s",
            target_id,
            target.display_url,
        )
        scan_queued = True
        try:
            await self.__queue_deep_scan(target=target, target_id=target_id)
        except ScanAlreadyQueuedError:
            # The scheduler found the new target first.
            pass
        except Exception as error:
            # The target is stored: adding it again would be refused.
            await self.__error_service.save(error=error)
            scan_queued = False
        return OverwatchTargetAdded(
            target_id=target_id,
            target_url=target.display_url,
            search=target.search,
            filter_lines=filter_lines(target=target),
            scan_queued=scan_queued,
        )

    async def list_targets(self, *, page_number: int) -> OverwatchTargetPage:
        """The targets not removed, oldest first; `page_number` clamped into 1..page_count."""
        async with self.__session_factory() as session:
            active_targets = await self.__target_repository.list_active(session=session)
            position = page_position(
                item_count=len(active_targets),
                page_size=TARGETS_PER_PAGE,
                page_number=page_number,
            )
            page_end = position.offset + TARGETS_PER_PAGE
            page_targets = active_targets[position.offset : page_end]
            page_target_ids = [target.id for target in page_targets]
            product_counts = await self.__product_repository.count_by_target(
                session=session, target_ids=page_target_ids
            )
            last_scan_times = await self.__scan_repository.last_finished_at_by_target(
                session=session, target_ids=page_target_ids
            )
        summaries = []
        for target in page_targets:
            described = describe_label(
                label=scan_label(target=scan_target_from_stored(target=target)),
                scraper_registry=self.__scraper_registry,
            )
            summaries.append(
                OverwatchTargetSummary(
                    **described.model_dump(),
                    target_id=target.id,
                    last_scan_at=last_scan_times.get(target.id),
                    product_count=product_counts.get(target.id, 0),
                )
            )
        return OverwatchTargetPage(
            targets=tuple(summaries),
            page_number=position.page_number,
            page_count=position.page_count,
        )

    async def request_scan(self, *, target_id: int) -> int:
        """Queue a deep scan of the target now; the `scans_ahead` of `ScanPool.submit`."""
        async with self.__session_factory() as session:
            target = await self.__get_active_target(
                session=session, target_id=target_id
            )
        return await self.__queue_deep_scan(
            target=scan_target_from_stored(target=target), target_id=target_id
        )

    async def remove_target(self, *, target_id: int) -> None:
        """Mark the target removed; its products, snapshots, reads and scans stay."""
        async with self.__changing_targets, self.__session_factory() as session:
            target = await self.__get_active_target(
                session=session, target_id=target_id
            )
            await self.__target_repository.mark_deleted(
                session=session, target=target, deleted_at=self.__now()
            )
            await session.commit()
        logger.info("Overwatch target removed: target_id=%d", target_id)

    async def build_csv(self, *, target_id: int) -> TargetCsv:
        """Every product the target's scans read, latest snapshot each, typed now."""
        async with self.__session_factory() as session:
            target = await self.__get_active_target(
                session=session, target_id=target_id
            )
            stored_rows = await self.__snapshot_repository.list_latest_for_target(
                session=session, target_id=target_id
            )
        products: list[Product] = []
        for stored_product, snapshot in stored_rows:
            try:
                with error_context(
                    "typing a stored product",
                    target_id=target_id,
                    product_id=stored_product.id,
                    snapshot_id=snapshot.id,
                ):
                    products.append(
                        self.__scraper_registry.to_product(
                            scraped=scraped_from_stored(
                                product=stored_product, snapshot=snapshot
                            )
                        )
                    )
            except Exception as error:
                await self.__error_service.save(error=error)
        return TargetCsv(
            csv_file=build_products_csv(
                products=products,
                source=target.source,
                category_path=target.category_path,
                csv_kind="overwatch",
                now=self.__now(),
            ),
            product_count=len(products),
            products_left_out=len(stored_rows) - len(products),
        )

    async def __get_active_target(
        self, *, session: AsyncSession, target_id: int
    ) -> OverwatchTarget:
        target = await self.__target_repository.get_active(
            session=session, target_id=target_id
        )
        if target is None:
            raise TargetNotFoundError(f"no target {target_id}, or it was removed")
        return target

    async def __queue_deep_scan(self, *, target: ScanTarget, target_id: int) -> int:
        submitted = await self.__scan_pool.submit(
            target_scan_request(
                target=target,
                target_id=target_id,
                kind=ScanKind.DEEP,
                target_scan_service=self.__target_scan_service,
            )
        )
        return submitted.scans_ahead
