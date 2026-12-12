"""One product seen by one scan, pointing at the snapshot it matched."""

from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Identity, Index
from sqlalchemy.orm import Mapped, mapped_column

from src.db.models.base import Base


class Read(Base):
    __tablename__ = "reads"
    __table_args__ = (
        Index("ix_reads_scan_id", "scan_id"),
        Index("ix_reads_product_id", "product_id"),
    )

    id: Mapped[int] = mapped_column(Identity(), primary_key=True)
    product_id: Mapped[int] = mapped_column(ForeignKey("products.id"))
    snapshot_id: Mapped[int] = mapped_column(ForeignKey("snapshots.id"))
    scan_id: Mapped[int] = mapped_column(ForeignKey("scans.id"))
    read_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
