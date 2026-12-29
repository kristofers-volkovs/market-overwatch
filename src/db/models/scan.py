"""One scan, of a target or (target_id empty) of none."""

from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import DateTime, ForeignKey, Identity, Index, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.db.models.base import Base


class ScanKind(StrEnum):
    SHALLOW = "shallow"
    DEEP = "deep"
    MANUAL = "manual"


class ScanStatus(StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    FINISHED = "finished"
    PARTIAL = "partial"
    FAILED = "failed"
    # The application stopped before the scan ended.
    INTERRUPTED = "interrupted"


UNENDED_STATUSES = (ScanStatus.QUEUED, ScanStatus.RUNNING)


class Scan(Base):
    __tablename__ = "scans"
    __table_args__ = (
        Index("ix_scans_target_id_id", "target_id", "id"),
        Index("ix_scans_finished_at_id", "finished_at", "id"),
    )

    id: Mapped[int] = mapped_column(Identity(), primary_key=True)
    target_id: Mapped[int | None] = mapped_column(ForeignKey("overwatch_targets.id"))
    # What was scanned, also when no target row says it: `ScanLabel` of `app`.
    label: Mapped[dict[str, Any]] = mapped_column(JSONB)
    # Plain strings, no database enum.
    kind: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16))
    stats: Mapped[dict[str, Any]] = mapped_column(JSONB)
    # Empty until the scan leaves the queue.
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
