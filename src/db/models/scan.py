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
    RUNNING = "running"
    FINISHED = "finished"
    PARTIAL = "partial"
    FAILED = "failed"


class Scan(Base):
    __tablename__ = "scans"
    __table_args__ = (Index("ix_scans_target_id_id", "target_id", "id"),)

    id: Mapped[int] = mapped_column(Identity(), primary_key=True)
    target_id: Mapped[int | None] = mapped_column(ForeignKey("overwatch_targets.id"))
    # Plain strings, no database enum: chunk 5 adds statuses.
    kind: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16))
    stats: Mapped[dict[str, Any]] = mapped_column(JSONB)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
