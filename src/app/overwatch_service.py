"""Watched targets: add, list, scan now, remove, and a target's CSV from stored snapshots."""

import logging
from collections.abc import Callable, Sequence
from datetime import datetime
from functools import partial

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from src.app.csv_export import build_csv_file, products_to_csv
from src.app.dto import (
    FilterForm,
    OverwatchTargetAdded,
    OverwatchTargetPage,
    OverwatchTargetSummary,
    TargetCsv,
)
from src.app.exceptions import (
    DuplicateTargetError,
    ScanAlreadyQueuedError,
    TargetNotFoundError,
)
from src.app.scan_queue import ScanQueue
from src.app.scrape_service import (
    MAX_PAGES,
    NO_CATEGORY_CSV_NAME,
    filter_lines,
    utc_now,
)
from src.app.scraper_registry import ScraperRegistry
from src.app.target_resolver import TargetResolver
from src.app.target_scan_service import TargetScanService, scan_target_from_row
from src.configs import error_context, handle_error
from src.db import OverwatchTarget, ScanKind, Snapshot, StoredProduct
from src.db.repositories.protocols import (
    OverwatchTargetRepositoryProtocol,
    ProductRepositoryProtocol,
    ScanRepositoryProtocol,
    SnapshotRepositoryProtocol,
)
from src.products import FilterValue, Product, RawField, ScrapedProduct
from src.scrapers.protocols import ScanTarget

logger = logging.getLogger(__name__)

TARGETS_PER_PAGE = 5

type TargetIdentity = tuple[
    str,
    tuple[tuple[str, str], ...],
    str,
    frozenset[tuple[str, str | None, str | None, str | None]],
]


def target_identity(*, target: ScanTarget) -> TargetIdentity:
    """What makes two targets equal; a filter's label and display are left out."""
    return (
        target.source,
        tuple(sorted(target.payload.items())),
        target.search,
        frozenset(
            (
                filter_value.key,
                filter_value.minimum,
                filter_value.maximum,
                filter_value.value,
            )
            for filter_value in target.filters
        ),
    )


def scraped_from_rows(*, product: StoredProduct, snapshot: Snapshot) -> ScrapedProduct:
    """The product as scraped when its snapshot was written."""
    return ScrapedProduct(
        source=product.source,
        source_id=product.source_id,
        url=product.url,
        category_path=product.category_path,
        title=snapshot.title,
        description=snapshot.description,
        price=snapshot.price,
        currency=snapshot.currency,
        raw_fields=tuple(
            RawField.model_validate(raw_field) for raw_field in snapshot.raw_fields
        ),
        scraped_at=snapshot.created_at,
    )


class OverwatchService:
    def __init__(
        self,
        *,
        session_factory: async_sessionmaker[AsyncSession],
        target_resolver: TargetResolver,
        scan_queue: ScanQueue,
        target_scan_service: TargetScanService,
        scraper_registry: ScraperRegistry,
        target_repository: OverwatchTargetRepositoryProtocol,
        product_repository: ProductRepositoryProtocol,
        snapshot_repository: SnapshotRepositoryProtocol,
        scan_repository: ScanRepositoryProtocol,
        now: Callable[[], datetime] = utc_now,
    ) -> None:
        self.__session_factory = session_factory
        self.__target_resolver = target_resolver
        self.__scan_queue = scan_queue
        self.__target_scan_service = target_scan_service
        self.__scraper_registry = scraper_registry
        self.__target_repository = target_repository
        self.__product_repository = product_repository
        self.__snapshot_repository = snapshot_repository
        self.__scan_repository = scan_repository
        self.__now = now

    async def describe_filters(
        self, *, url: str | None, search: str | None
    ) -> FilterForm:
        """The filters the target offers; none for a search."""
        return await self.__target_resolver.describe_filters(url=url, search=search)

    async def add_target(
        self,
        *,
        url: str | None,
        search: str | None,
        filters: Sequence[FilterValue] = (),
    ) -> OverwatchTargetAdded:
        """Store the target unless an equal one is watched, then queue a deep scan of it."""
        target = self.__target_resolver.resolve(url=url, search=search, filters=filters)
        identity = target_identity(target=target)
        async with self.__session_factory() as session:
            active = await self.__target_repository.list_active(session=session)
            if any(
                target_identity(target=scan_target_from_row(target=stored)) == identity
                for stored in active
            ):
                raise DuplicateTargetError(
                    f"{target.display_url} with these search words and filters is already watched"
                )
            stored = await self.__target_repository.add(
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
            target_id = stored.id
        logger.info(
            "Overwatch target added: target_id=%d target=%s",
            target_id,
            target.display_url,
        )
        scans_ahead = self.__queue_deep_scan(target_id=target_id)
        return OverwatchTargetAdded(
            target_id=target_id,
            target_url=target.display_url,
            search=target.search,
            filter_lines=filter_lines(target=target),
            pages=MAX_PAGES,
            scans_ahead=scans_ahead,
        )

    async def list_targets(self, *, page: int) -> OverwatchTargetPage:
        """The targets not removed, oldest first; `page` clamped into 1..page_count."""
        async with self.__session_factory() as session:
            active = await self.__target_repository.list_active(session=session)
            page_count = -(-len(active) // TARGETS_PER_PAGE)
            shown_page = max(1, min(page, page_count))
            first_index = (shown_page - 1) * TARGETS_PER_PAGE
            shown = active[first_index : first_index + TARGETS_PER_PAGE]
            shown_ids = [target.id for target in shown]
            product_counts = await self.__product_repository.count_by_target(
                session=session, target_ids=shown_ids
            )
            last_scans = await self.__scan_repository.last_finished_at_by_target(
                session=session, target_ids=shown_ids
            )
        summaries = []
        for number, target in enumerate(shown, start=first_index + 1):
            product_class = self.__scraper_registry.product_class(
                source=target.source, category_path=target.category_path
            )
            summaries.append(
                OverwatchTargetSummary(
                    target_id=target.id,
                    number=number,
                    product_type=product_class.product_type,
                    product_category=product_class.product_category,
                    target_url=target.display_url,
                    search=target.search,
                    filter_lines=filter_lines(
                        target=scan_target_from_row(target=target)
                    ),
                    last_scan_at=last_scans.get(target.id),
                    product_count=product_counts.get(target.id, 0),
                )
            )
        return OverwatchTargetPage(
            targets=tuple(summaries), page=shown_page, page_count=page_count
        )

    async def request_scan(self, *, target_id: int) -> int:
        """Queue a deep scan of the target now; the number of scans ahead of it."""
        async with self.__session_factory() as session:
            await self.__get_active_target(session=session, target_id=target_id)
        if self.__scan_queue.has_target(target_id=target_id):
            raise ScanAlreadyQueuedError(
                f"target {target_id} already has a scan waiting or running"
            )
        return self.__queue_deep_scan(target_id=target_id)

    async def remove_target(self, *, target_id: int) -> None:
        """Mark the target removed; its products, snapshots, reads and scans stay."""
        async with self.__session_factory() as session:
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
        rows_left_out = 0
        for product, snapshot in stored_rows:
            try:
                with error_context(
                    "typing a stored product",
                    target_id=target_id,
                    product_id=product.id,
                    snapshot_id=snapshot.id,
                ):
                    products.append(
                        self.__scraper_registry.to_product(
                            scraped=scraped_from_rows(
                                product=product, snapshot=snapshot
                            )
                        )
                    )
            except Exception as exc:
                handle_error(exc)
                rows_left_out += 1
        if not products:
            return TargetCsv(
                csv_file=None, product_count=0, rows_left_out=rows_left_out
            )
        category_name = (
            target.category_path.rsplit("/", maxsplit=1)[-1] or NO_CATEGORY_CSV_NAME
        )
        filename_stem = (
            f"{target.source}-{category_name}-overwatch-{self.__now():%Y%m%d-%H%M%S}"
        )
        return TargetCsv(
            csv_file=build_csv_file(
                content=products_to_csv(products=products),
                filename_stem=filename_stem,
            ),
            product_count=len(products),
            rows_left_out=rows_left_out,
        )

    async def __get_active_target(
        self, *, session: AsyncSession, target_id: int
    ) -> OverwatchTarget:
        target = await self.__target_repository.get_by_id(
            session=session, row_id=target_id
        )
        if target is None or target.is_deleted:
            raise TargetNotFoundError(f"no target {target_id}, or it was removed")
        return target

    def __queue_deep_scan(self, *, target_id: int) -> int:
        return self.__scan_queue.submit(
            job=partial(
                self.__target_scan_service.scan_target,
                target_id=target_id,
                kind=ScanKind.DEEP,
                page_limit=MAX_PAGES,
            ),
            target_id=target_id,
        )
