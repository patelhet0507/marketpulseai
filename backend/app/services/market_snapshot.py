"""Shared market index snapshot used by the markets page and overview."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.market import Instrument, PriceBar
from app.schemas.market import MarketIndexOut

INDEX_TICKERS = ("^NSEI", "^BSESN", "^GSPC", "^IXIC", "^DJI", "SPY", "^FTSE", "^N225", "^GDAXI")


def compute_market_indices(db: Session) -> list[MarketIndexOut]:
    instruments = db.scalars(
        select(Instrument).where(Instrument.ticker.in_(INDEX_TICKERS), Instrument.is_active.is_(True))
    ).all()
    output: list[MarketIndexOut] = []
    for instrument in instruments:
        bars = list(
            db.scalars(
                select(PriceBar)
                .where(PriceBar.instrument_id == instrument.id, PriceBar.interval == "1d")
                .order_by(PriceBar.timestamp.desc())
                .limit(2)
            ).all()
        )[::-1]
        last = bars[-1] if bars else None
        change = None
        if len(bars) == 2 and bars[0].close:
            change = round((bars[1].close / bars[0].close - 1) * 100, 4)
        output.append(
            MarketIndexOut(
                code=instrument.ticker,
                name=instrument.name,
                country=instrument.country or "",
                last=last.close if last else None,
                change_pct=change,
                as_of=last.timestamp if last else None,
                source=last.source if last else "no price data",
                is_synthetic=last.is_synthetic if last else False,
            )
        )
    return output
