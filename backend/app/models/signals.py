"""Market Signals: operator-maintained index constituent datasets.

Angel One SmartAPI does not provide index constituent lists. Constituents are
therefore imported from a separately supplied, reliable dataset and carry
explicit provenance (source name, source URL, dataset date). Nothing here is
fabricated: an index universe with no imported dataset reports as unavailable.
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import Date, DateTime, Index, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class IndexConstituent(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "index_constituents"
    __table_args__ = (
        UniqueConstraint("index_code", "exchange", "symbol", name="uq_index_constituent"),
        Index("ix_index_constituents_index", "index_code"),
    )

    # Canonical universe code, e.g. NIFTY50, NIFTYNEXT50, NIFTY100,
    # NIFTY200, NIFTY500, BANKNIFTY, SENSEX, BSE100, BSE200, BSE500.
    index_code: Mapped[str] = mapped_column(String(32), nullable=False)
    exchange: Mapped[str] = mapped_column(String(8), nullable=False)  # NSE / BSE
    symbol: Mapped[str] = mapped_column(String(64), nullable=False)
    company_name: Mapped[str | None] = mapped_column(String(255))
    # Provenance of the constituent dataset itself.
    dataset_source: Mapped[str] = mapped_column(String(128), nullable=False)
    dataset_url: Mapped[str | None] = mapped_column(String(512))
    dataset_date: Mapped[date] = mapped_column(Date, nullable=False)
    imported_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
