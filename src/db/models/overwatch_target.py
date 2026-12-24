"""A category, search or both the owner watches."""

from datetime import datetime

from sqlalchemy import DateTime, Identity, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from src.db.models.base import Base


class OverwatchTarget(Base):
    __tablename__ = "overwatch_targets"

    id: Mapped[int] = mapped_column(Identity(), primary_key=True)
    source: Mapped[str] = mapped_column(Text)
    category_path: Mapped[str] = mapped_column(Text)
    display_url: Mapped[str] = mapped_column(Text)
    search: Mapped[str] = mapped_column(Text)
    filters: Mapped[list[dict[str, str | None]]] = mapped_column(JSONB)
    payload: Mapped[dict[str, str]] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    is_deleted: Mapped[bool]
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
