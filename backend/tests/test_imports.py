"""CSV imports, Yahoo symbol mapping and price ingestion."""

from __future__ import annotations

from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import func, select

from app.connectors.prices import PricePoint, PriceProvider, PriceProviderCapabilities
from app.core.config import get_settings
from app.models.market import Instrument, PriceBar
from app.services.imports import import_instruments_csv, import_prices_csv
from app.services.market_data import PriceIngestionService, yahoo_symbol_for


def _instrument(ticker: str, meta: dict | None = None) -> Instrument:
    instrument = Instrument(ticker=ticker, name=f"{ticker} Name", exchange_id="x", meta=meta or {})
    return instrument


def test_yahoo_symbol_mapping():
    assert yahoo_symbol_for(_instrument("^NSEI"), "NSE") == "^NSEI"
    assert yahoo_symbol_for(_instrument("^BSESN"), "BSE") == "^BSESN"
    assert yahoo_symbol_for(_instrument("RELIANCE"), "NSE") == "RELIANCE.NS"
    assert yahoo_symbol_for(_instrument("TCS"), "BSE") == "TCS.BO"
    assert yahoo_symbol_for(_instrument("AAPL"), "NASDAQ") == "AAPL"
    assert yahoo_symbol_for(_instrument("SPY"), "NYSE") == "SPY"
    assert yahoo_symbol_for(_instrument("SAP"), "XETRA") is None
    assert yahoo_symbol_for(_instrument("SAP", {"yahoo_symbol": "SAP.DE"}), "XETRA") == "SAP.DE"


def test_import_instruments_csv(seeded_db):
    db = seeded_db
    csv_text = (
        "ticker,name,exchange,sector,aliases,yahoo_symbol\n"
        "NEWCO1,New Company One Ltd,NSE,Technology,NewCo|NCO,NEWCO1.NS\n"
        "RELIANCE,Reliance Industries Ltd,NSE,Energy,,\n"
        "NEWCO2,New Company Two Ltd,NSE,Financials,,\n"
        "NEWCO1,New Company One Ltd,NSE,Technology,,\n"
        "BADROW,,NSE,,\n"
    )
    report = import_instruments_csv(db, csv_text)
    assert report.rows == 5
    assert report.imported == 2
    assert report.skipped == 2  # existing RELIANCE + duplicate NEWCO1
    assert len(report.errors) == 1
    assert "name is required" in report.errors[0]

    newco = db.scalar(select(Instrument).where(Instrument.ticker == "NEWCO1"))
    assert newco is not None
    assert newco.aliases == ["NewCo", "NCO"]
    assert newco.provider_symbols["yahoo"] == "NEWCO1.NS"


def test_import_instruments_default_exchange(seeded_db):
    report = import_instruments_csv(
        seeded_db, "ticker,name\nDEFAULTCO,Default Exchange Co\n", default_exchange_code="NSE"
    )
    assert report.imported == 1


def test_import_prices_csv(seeded_db):
    db = seeded_db
    aapl = db.scalar(select(Instrument).where(Instrument.ticker == "AAPL"))
    csv_text = (
        "timestamp,open,high,low,close,volume\n"
        "2024-06-03T12:00:00Z,190,195,189,194,1000000\n"
        "2024-06-04,191,196,190,195,1200000\n"
        "2024-06-03T12:00:00Z,190,195,189,194,1000000\n"
        "2024-06-05,200,190,180,185,900000\n"
    )
    report = import_prices_csv(db, aapl, csv_text)
    assert report.rows == 4
    assert report.imported == 2
    assert report.skipped == 1
    assert len(report.errors) == 1
    assert "inconsistent OHLC" in report.errors[0]
    assert db.scalar(select(func.count()).select_from(PriceBar).where(PriceBar.instrument_id == aapl.id)) == 2

    synthetic = import_prices_csv(
        db, aapl, "timestamp,open,high,low,close,is_synthetic\n2024-06-06,190,195,189,194,1\n"
    )
    assert synthetic.imported == 1
    assert any("synthetic" in warning for warning in synthetic.warnings)


class FakePriceProvider(PriceProvider):
    key = "fake"
    display_name = "Fake price provider"
    capabilities = PriceProviderCapabilities(notes="test only")

    async def fetch_ohlcv(self, symbol: str, *, interval: str = "1d", start=None, end=None):
        return [
            PricePoint(datetime(2024, 6, 3, tzinfo=timezone.utc), 10, 12, 9, 11, volume=100),
            PricePoint(datetime(2024, 6, 4, tzinfo=timezone.utc), 11, 13, 10, 12, volume=200),
        ]


@pytest.mark.asyncio
async def test_price_ingestion_deduplicates(seeded_db):
    db = seeded_db
    aapl = db.scalar(select(Instrument).where(Instrument.ticker == "AAPL"))
    service = PriceIngestionService(db, get_settings(), provider=FakePriceProvider())
    stored = await service.fetch_and_store(aapl)
    assert stored == 2
    again = await service.fetch_and_store(aapl)
    assert again == 0
    bars = db.scalars(select(PriceBar).where(PriceBar.instrument_id == aapl.id)).all()
    assert len(bars) == 2
    assert all(bar.source == "fake" and bar.is_synthetic is False for bar in bars)


def test_price_fetch_api_refuses_when_disabled(seeded_db, client):
    aapl = seeded_db.scalar(select(Instrument).where(Instrument.ticker == "AAPL"))
    response = client.post(f"/api/instruments/{aapl.id}/prices/fetch")
    assert response.status_code == 503
    body = response.json()
    assert body["error"]["code"] == "CONNECTOR_UNAVAILABLE"
    assert body["success"] is False
    assert "ENABLE_YAHOO_PRICES" in body["detail"]


def test_instruments_import_api(seeded_db, client):
    response = client.post(
        "/api/instruments/import",
        json={
            "exchange_code": "NSE",
            "csv": "ticker,name\nAPICO,API Imported Co\n",
        },
    )
    assert response.status_code == 200, response.text
    report = response.json()
    assert report["imported"] == 1
    assert report["errors"] == []


def test_prices_import_api(seeded_db, client):
    aapl = seeded_db.scalar(select(Instrument).where(Instrument.ticker == "AAPL"))
    response = client.post(
        f"/api/instruments/{aapl.id}/prices/import",
        json={"csv": "timestamp,open,high,low,close\n2024-07-01,100,110,99,105\n"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["imported"] == 1
