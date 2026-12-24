"""OHLCV validation, auditable rejections and market-data freshness."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from sqlalchemy import func, select

from app.core.config import get_settings
from app.models.market import Instrument, PriceBar, PriceDataIssue
from app.services.imports import import_prices_csv
from app.services.market_quality import assess_bar, market_quality_summary


def _assess(**overrides):
    base = dict(
        open_=100.0,
        high=105.0,
        low=95.0,
        close=102.0,
        volume=1000.0,
        adj_close=101.0,
        timestamp=datetime.now(timezone.utc),
        trading_date=date(2024, 6, 3),  # Monday
        previous_close=100.0,
        jump_threshold=0.35,
    )
    base.update(overrides)
    return assess_bar(**base)


def test_ohlcv_rejections():
    status, _, issues = _assess(high=90.0)
    assert status == "REJECTED"
    assert any(issue.code == "INVALID_OHLC_RANGE" for issue in issues)

    status, _, issues = _assess(volume=-5)
    assert status == "REJECTED" and issues[0].code == "NEGATIVE_VOLUME"

    status, _, issues = _assess(close=-1.0)
    assert status == "REJECTED" and issues[0].code == "NON_POSITIVE_PRICE"

    status, _, issues = _assess(timestamp=datetime.now(timezone.utc) + timedelta(days=5))
    assert status == "REJECTED" and issues[0].code == "FUTURE_TIMESTAMP"

    status, _, issues = _assess(row_currency="USD", instrument_currency="INR")
    assert status == "REJECTED" and issues[0].code == "CURRENCY_MISMATCH"


def test_suspect_flags_do_not_reject():
    status, flags, issues = _assess(close=160.0, high=165.0)
    assert status == "SUSPECT"
    assert "UNEXPECTED_PRICE_JUMP" in flags
    assert any(issue.code == "UNEXPECTED_PRICE_JUMP" for issue in issues)

    status, flags, issues = _assess(trading_date=date(2024, 6, 8))  # Saturday
    assert status == "SUSPECT" and "WEEKEND_TIMESTAMP" in flags

    status, flags, _ = _assess(adj_close=None)
    assert status == "VALID"
    assert "MISSING_ADJUSTED_CLOSE" in flags


def test_rejected_csv_row_is_preserved_as_issue(seeded_db):
    db = seeded_db
    aapl = db.scalar(select(Instrument).where(Instrument.ticker == "AAPL"))
    before = db.scalar(select(func.count()).select_from(PriceBar).where(PriceBar.instrument_id == aapl.id))

    report = import_prices_csv(db, aapl, "timestamp,open,high,low,close\n2024-07-01,100,90,99,105\n")
    assert report.imported == 0
    assert report.errors

    issues = db.scalars(select(PriceDataIssue).where(PriceDataIssue.instrument_id == aapl.id)).all()
    assert len(issues) == 1
    issue = issues[0]
    assert issue.issue_code == "INVALID_OHLC_RANGE"
    assert issue.severity == "REJECT"
    assert issue.row_data["close"] == 105.0
    assert "OHLC" in issue.reason

    after = db.scalar(select(func.count()).select_from(PriceBar).where(PriceBar.instrument_id == aapl.id))
    assert after == before


def test_price_jump_is_stored_as_suspect_with_reason(seeded_db):
    db = seeded_db
    aapl = db.scalar(select(Instrument).where(Instrument.ticker == "AAPL"))
    report = import_prices_csv(
        db,
        aapl,
        "timestamp,open,high,low,close\n2024-07-01,100,110,99,100\n2024-07-02,100,170,99,165\n",
    )
    assert report.imported == 2
    bars = db.scalars(
        select(PriceBar).where(PriceBar.instrument_id == aapl.id).order_by(PriceBar.timestamp)
    ).all()
    assert bars[0].validation_status == "VALID"
    assert bars[1].validation_status == "SUSPECT"
    assert "UNEXPECTED_PRICE_JUMP" in bars[1].quality_flags
    assert bars[1].trading_date is not None
    assert bars[1].collected_at is not None
    issue = db.scalar(select(PriceDataIssue).where(PriceDataIssue.issue_code == "UNEXPECTED_PRICE_JUMP"))
    assert issue is not None


def _add_bar(db, instrument: Instrument, timestamp: datetime, close: float) -> None:
    db.add(
        PriceBar(
            instrument_id=instrument.id,
            interval="1d",
            timestamp=timestamp,
            open=close,
            high=close * 1.01,
            low=close * 0.99,
            close=close,
            volume=1000,
            source="test-fixture",
            is_synthetic=False,
            validation_status="VALID",
        )
    )


def test_stale_detection_and_missing_business_days(seeded_db):
    db = seeded_db
    aapl = db.scalar(select(Instrument).where(Instrument.ticker == "AAPL"))
    old = datetime.now(timezone.utc) - timedelta(days=20)
    _add_bar(db, aapl, old, 100.0)
    _add_bar(db, aapl, old + timedelta(days=10), 101.0)
    db.commit()

    summary = market_quality_summary(db, get_settings())
    quality = next(item for item in summary.instruments if item.instrument_id == aapl.id)
    assert quality.stale is True
    assert quality.missing_business_days > 0
    assert summary.instruments_stale >= 1

    _add_bar(db, aapl, datetime.now(timezone.utc), 102.0)
    db.commit()
    refreshed = market_quality_summary(db, get_settings())
    quality = next(item for item in refreshed.instruments if item.instrument_id == aapl.id)
    assert quality.stale is False
    assert quality.bars == 3


def test_quality_api_returns_real_aggregates(seeded_db, client):
    response = client.get("/api/data-quality/summary")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["instruments_total"] >= 32
    assert body["total_bars"] >= 0
    assert "provider_mix" in body

    issues = client.get("/api/data-quality/issues")
    assert issues.status_code == 200
    assert issues.json()["total"] == 0
