"""One ad of a source, whatever list showed it."""

from datetime import datetime

from sqlalchemy import DateTime, Identity, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from src.db.models.base import Base


class StoredProduct(Base):
    __tablename__ = "products"
    __table_args__ = (
        UniqueConstraint("source", "source_id", name="uq_products_source_source_id"),
    )

    id: Mapped[int] = mapped_column(Identity(), primary_key=True)
    source: Mapped[str] = mapped_column(Text)
    source_id: Mapped[str] = mapped_column(Text)
    url: Mapped[str] = mapped_column(Text)
    category_path: Mapped[str] = mapped_column(Text)
    first_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
