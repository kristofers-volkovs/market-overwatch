"""An exception that was caught, inside a scan or (scan_id empty) outside any."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import DateTime, ForeignKey, Index, Text
from sqlalchemy.orm import Mapped, mapped_column

from src.db.models.base import Base


class StoredError(Base):
    __tablename__ = "errors"
    __table_args__ = (Index("ix_errors_scan_id_created_at", "scan_id", "created_at"),)

    id: Mapped[UUID] = mapped_column(primary_key=True)
    scan_id: Mapped[int | None] = mapped_column(ForeignKey("scans.id"))
    error_type: Mapped[str] = mapped_column(Text)
    message: Mapped[str] = mapped_column(Text)
    stack_trace: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
