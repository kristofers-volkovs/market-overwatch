"""A line of the application's log, of a scan or (scan_id empty) of none."""

from datetime import datetime

from sqlalchemy import DateTime, Identity, Text
from sqlalchemy.orm import Mapped, mapped_column

from src.db.models.base import Base


class StoredLogRecord(Base):
    __tablename__ = "logs"

    id: Mapped[int] = mapped_column(Identity(), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    level: Mapped[str] = mapped_column(Text)
    logger: Mapped[str] = mapped_column(Text)
    location: Mapped[str] = mapped_column(Text)
    message: Mapped[str] = mapped_column(Text)
    traceback: Mapped[str | None] = mapped_column(Text)
    # No foreign key: a scan that did nothing loses its row and keeps its lines.
    scan_id: Mapped[int | None] = mapped_column(index=True)
