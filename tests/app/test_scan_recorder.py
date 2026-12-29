import logging
from collections.abc import Awaitable, Callable
from datetime import timedelta
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from src.app import ScanRecorder
from src.app.active_scan import ActiveScan
from src.app.dto import ScanCounts, ScanStats
from src.db import Scan, ScanKind, ScanRepository, ScanStatus, StoredError
from src.products import FilterValue
from tests.app.conftest import FakeClock, make_request, table_rows
from tests.conftest import (
    FIXED_NOW,
    TARGET,
    AddStoredError,
    AddStoredScan,
    AddStoredTarget,
)

FILTERED_TARGET = TARGET.model_copy(
    update={
        "filters": (
            FilterValue(key="price", label="Cena", maximum="300", display="max 300"),
        )
    }
)


async def only_scan(*, session: AsyncSession) -> dict[str, Any]:
    [row] = await table_rows(session=session, table=Scan.__table__)
    return row


class TestScanRecorder:
    async def test_a_scan_from_queued_to_finished(
        self, scan_recorder: ScanRecorder, clock: FakeClock, session: AsyncSession
    ) -> None:
        scan = await scan_recorder.add(
            make_request(target=FILTERED_TARGET, kind=ScanKind.MANUAL)
        )

        queued = await only_scan(session=session)
        assert queued["id"] == scan.scan_id
        assert queued["target_id"] is None
        assert queued["kind"] == "manual"
        assert queued["status"] == "queued"
        assert queued["started_at"] is None
        assert queued["finished_at"] is None
        assert queued["label"] == {
            "source": "sslv",
            "category_path": TARGET.category_path,
            "target_url": TARGET.display_url,
            "search": "",
            "filter_lines": ["Cena: max 300"],
        }

        await scan_recorder.start(scan)
        running = await only_scan(session=session)
        assert (running["status"], running["started_at"]) == ("running", FIXED_NOW)
        assert running["stats"]["activity"] == "opening the list"

        clock.seconds += 42
        scan.activity = "listing page 2/3"
        scan.counts = ScanCounts(pages_read=1, page_count=3)
        await scan_recorder.write_progress(scan)
        progress = (await only_scan(session=session))["stats"]
        assert progress["activity"] == "listing page 2/3"
        assert (progress["pages_read"], progress["page_count"]) == (1, 3)
        assert progress["elapsed_seconds"] == 42

        clock.seconds += 8
        await scan_recorder.end(scan=scan, status=ScanStatus.FINISHED)
        finished = await only_scan(session=session)
        assert (finished["status"], finished["finished_at"]) == ("finished", FIXED_NOW)
        assert finished["stats"]["activity"] == ""
        assert finished["stats"]["elapsed_seconds"] == 50

    async def test_an_error_is_saved_counted_and_named_at_the_end(
        self,
        scan_recorder: ScanRecorder,
        session: AsyncSession,
        caplog: pytest.LogCaptureFixture,
    ) -> None:
        caplog.set_level(logging.INFO)
        scan = await scan_recorder.add(make_request())
        await scan_recorder.start(scan)

        await scan_recorder.save_error(scan=scan, error=ValueError("odd\n  page"))
        await scan_recorder.end(scan=scan, status=ScanStatus.FINISHED)

        [error] = await table_rows(session=session, table=StoredError.__table__)
        assert error["scan_id"] == scan.scan_id
        assert scan.error_ids == [error["id"]]
        assert (await only_scan(session=session))["stats"]["error_count"] == 1
        end_line = next(
            record.getMessage()
            for record in caplog.records
            if record.getMessage().startswith("Scan finished:")
        )
        assert end_line.endswith(f"errors={error['id']}")

    async def test_a_scan_that_did_nothing_leaves_no_row(
        self, scan_recorder: ScanRecorder, session: AsyncSession
    ) -> None:
        scan = await scan_recorder.add(make_request())
        await scan_recorder.start(scan)

        await scan_recorder.save_error(scan=scan, error=OSError("database away"))

        await scan_recorder.end(scan=scan, status=None)

        assert await table_rows(session=session, table=Scan.__table__) == []
        [error] = await table_rows(session=session, table=StoredError.__table__)
        assert error["scan_id"] is None

    async def test_a_start_that_was_not_written_is_made_up_for_later(
        self, scan_recorder: ScanRecorder, session: AsyncSession
    ) -> None:
        scan = await scan_recorder.add(make_request())
        # As when the database was away at the start.
        scan.start(now=FIXED_NOW - timedelta(minutes=1))

        await scan_recorder.end(scan=scan, status=ScanStatus.FINISHED)

        ended = await only_scan(session=session)
        assert ended["started_at"] == FIXED_NOW - timedelta(minutes=1)

    @pytest.mark.parametrize(
        "write",
        [
            ScanRecorder.start,
            ScanRecorder.write_progress,
            lambda recorder, scan: recorder.end(scan=scan, status=ScanStatus.FINISHED),
        ],
        ids=["start", "write_progress", "end"],
    )
    async def test_a_row_that_cannot_be_written_stops_no_scan(
        self,
        scan_recorder: ScanRecorder,
        session: AsyncSession,
        write: Callable[[ScanRecorder, ActiveScan], Awaitable[None]],
    ) -> None:
        scan = await scan_recorder.add(make_request())
        await scan_recorder.end(scan=scan, status=ScanStatus.FAILED)

        await write(scan_recorder, scan)

        assert len(scan.error_ids) == 1
        assert (await only_scan(session=session))["status"] == "failed"

    async def test_scans_the_last_run_left_are_interrupted(
        self,
        scan_recorder: ScanRecorder,
        session: AsyncSession,
        add_stored_target: AddStoredTarget,
        add_stored_scan: AddStoredScan,
        add_stored_error: AddStoredError,
    ) -> None:
        target = await add_stored_target()
        earlier = FIXED_NOW - timedelta(hours=1)
        left_running = await add_stored_scan(
            target=target, stats={"activity": "listing page 2/3", "error_count": 0}
        )
        # Saved just before the stop, so no progress has counted it.
        await add_stored_error(scan=left_running)
        await add_stored_scan(target=None, status=ScanStatus.QUEUED)
        await add_stored_scan(
            target=target, status=ScanStatus.FINISHED, finished_at=earlier
        )

        await scan_recorder.interrupt_unended()

        rows = await table_rows(session=session, table=Scan.__table__)
        assert [(row["status"], row["finished_at"]) for row in rows] == [
            ("interrupted", FIXED_NOW),
            ("interrupted", FIXED_NOW),
            ("finished", earlier),
        ]
        assert rows[0]["stats"] == {"activity": "listing page 2/3", "error_count": 1}
        # /overwatch list goes on naming the last scan that did end.
        last_finished = await ScanRepository().last_finished_at_by_target(
            session=session, target_ids=[target.id]
        )
        assert last_finished == {target.id: earlier}


def test_stats_take_what_is_live_from_the_scan() -> None:
    scan = ActiveScan(
        scan_id=1,
        request=make_request(),
        monotonic=lambda: 30.0,
        activity="fetching details 2/3",
        error_ids=[UUID(int=1)],
        started_at=FIXED_NOW,
        started_at_seconds=10.0,
    )
    stale = ScanStats(
        new_products=2, activity="queued", error_count=5, elapsed_seconds=1.0
    )

    assert scan.stats_with(stale) == ScanStats(
        new_products=2,
        activity="fetching details 2/3",
        error_count=1,
        elapsed_seconds=20.0,
    )
