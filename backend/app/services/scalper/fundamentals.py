"""Operator-maintained fundamentals dataset import with strict provenance.

Angel One SmartAPI is a market-data provider and does not supply these
fundamental fields. Values are accepted only from an explicitly attributed
operator dataset; missing metrics remain NULL (rendered N/A) and never pass a
filter.
"""

from __future__ import annotations

import csv
import io
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.base import new_uuid, utcnow
from app.models.market import Instrument
from app.models.scalper import InstrumentFundamentals

METRIC_FIELDS = (
    "market_cap_cr", "profit_growth_5y", "sales_growth_5y",
    "avg_roe_5y", "avg_opm_5y", "debt_to_equity",
    "promoter_holding", "fii_holding", "dii_holding", "peg_ratio",
)


def _float(value: Any) -> float | None:
    if value is None or str(value).strip() in {"", "N/A", "NA", "null", "None", "-"}:
        return None
    try:
        v = float(str(value).replace(",", ""))
        return v if v == v else None
    except (TypeError, ValueError):
        return None


def import_fundamentals_csv(
    db: Session,
    csv_text: str,
    *,
    source: str,
    last_updated_at: datetime,
    source_url: str | None = None,
) -> dict[str, Any]:
    """Upsert fundamentals rows keyed by instrument ticker/exchange.

    Required columns: ``ticker`` (and optionally ``exchange``), plus any of
    ``METRIC_FIELDS``. Unknown tickers are skipped and reported, never created
    with fabricated values.
    """
    if not source or not source.strip():
        raise ValueError("A dataset source attribution is required")
    if last_updated_at.tzinfo is None:
        last_updated_at = last_updated_at.replace(tzinfo=timezone.utc)
    reader = csv.DictReader(io.StringIO(csv_text))
    fieldnames = {name.strip().lower() for name in (reader.fieldnames or [])}
    if "ticker" not in fieldnames:
        raise ValueError("CSV must include a 'ticker' column")
    instruments = {
        (inst.exchange_id, inst.ticker.upper()): inst
        for inst in db.scalars(select(Instrument).where(Instrument.is_active.is_(True))).all()
    }
    from app.models.market import Exchange
    exchanges = {ex.id: ex.code.upper() for ex in db.scalars(select(Exchange)).all()}
    by_key = {(exchanges.get(inst.exchange_id, ""), inst.ticker.upper()): inst for inst in instruments.values()}

    updated = 0
    inserted = 0
    skipped: list[str] = []
    for raw in reader:
        row = {(k or "").strip().lower(): v for k, v in raw.items()}
        ticker = str(row.get("ticker") or "").strip().upper()
        if not ticker:
            continue
        ex_hint = str(row.get("exchange") or "").strip().upper()
        instrument = by_key.get((ex_hint, ticker)) if ex_hint else next(
            (inst for (ex, t), inst in by_key.items() if t == ticker and ex in {"NSE", "BSE"}), None
        )
        if instrument is None:
            skipped.append(ticker)
            continue
        existing = db.scalar(
            select(InstrumentFundamentals).where(InstrumentFundamentals.instrument_id == instrument.id)
        )
        metrics = {field: _float(row.get(field)) for field in METRIC_FIELDS}
        if existing is None:
            db.add(InstrumentFundamentals(
                id=new_uuid(),
                instrument_id=instrument.id,
                source=source.strip(),
                source_url=source_url,
                last_updated_at=last_updated_at,
                **metrics,
            ))
            inserted += 1
        else:
            existing.source = source.strip()
            existing.source_url = source_url
            existing.last_updated_at = last_updated_at
            for field, value in metrics.items():
                setattr(existing, field, value)
            updated += 1
    db.commit()
    return {
        "inserted": inserted,
        "updated": updated,
        "skipped_unknown_tickers": skipped[:50],
        "skipped_count": len(skipped),
        "source": source.strip(),
        "last_updated_at": last_updated_at.isoformat(),
        "note": "Missing metric values are stored as NULL (N/A), never treated as passing a filter.",
    }
