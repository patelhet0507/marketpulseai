"""Global market coverage: calendars, timezones, identifiers, previews, coverage API.

All offline: seeded reference data only, no provider calls. These tests pin the
honesty rules of the coverage feature - unconfigured exchanges report zero
stored instruments, weekday fallback is never presented as a verified holiday
calendar, and restricted providers report REQUIRES_AUTHORIZATION.
"""

from __future__ import annotations

import asyncio
from datetime import date, datetime, timezone

import pytest
from sqlalchemy import func, select

from app.connectors.prices import PriceProviderCapabilities
from app.core.config import get_settings
from app.models.market import Exchange, Instrument, MarketCalendar, PriceBar, PriceDataIssue, PriceProviderRun
from app.services.imports import import_calendar_csv, import_instruments_csv, import_prices_csv
from app.services.market_data import PriceIngestionService
from app.services.market_quality import market_quality_summary
from app.services.trading_calendar import TradingCalendar


NSE_CALENDAR_CSV = (
    "exchange,date,is_trading_day,open_time,close_time,is_early_close,holiday_name,calendar_source,note\n"
    "NSE,2024-06-03,true,09:15,15:30,false,,official_nse_calendar,\n"
    "NSE,2024-06-04,false,,,,Test Holiday,official_nse_calendar,\n"
    "NSE,2024-06-05,true,09:15,14:00,true,,official_nse_calendar,"
)


def _nse(db) -> Exchange:
    return db.scalar(select(Exchange).where(Exchange.code == "NSE"))


def _reliance(db) -> Instrument:
    return db.scalar(select(Instrument).where(Instrument.ticker == "RELIANCE"))


# --------------------------------------------------------------------------- #
# Exchange calendars: fallback vs explicit, holidays, early closes
# --------------------------------------------------------------------------- #


def test_weekday_fallback_is_explicitly_unverified():
    cal = TradingCalendar(exchange_code="NSE", timezone_name="Asia/Kolkata")
    assert cal.is_session(date(2024, 6, 3)) is True  # Monday
    assert cal.is_session(date(2024, 6, 8)) is False  # Saturday
    assert cal.has_explicit_calendar is False
    assert cal.uses_official_calendar is False
    assert cal.has_verified_coverage(date(2024, 6, 3), date(2024, 6, 7)) is False
    session = cal.session_for(date(2024, 6, 3))
    assert session is not None
    assert session.calendar_source == "weekday_fallback"
    assert session.is_explicit is False
    assert session.open_local is None  # fallback never invents market hours


def test_explicit_calendar_holiday_early_close_and_verified_range(seeded_db):
    db = seeded_db
    report = import_calendar_csv(db, NSE_CALENDAR_CSV)
    assert report.imported == 3
    assert report.errors == []

    cal = TradingCalendar.for_exchange(db, _nse(db))
    assert cal.is_session(date(2024, 6, 4)) is False  # Tuesday holiday overrides weekday rule
    assert cal.is_session(date(2024, 6, 5)) is True
    assert cal.covers_range(date(2024, 6, 3), date(2024, 6, 5)) is True
    assert cal.covers_range(date(2024, 6, 3), date(2024, 6, 6)) is False
    assert cal.has_verified_coverage(date(2024, 6, 3), date(2024, 6, 5)) is True
    assert cal.has_verified_coverage(date(2024, 6, 3), date(2024, 6, 6)) is False

    early = cal.session_for(date(2024, 6, 5))
    assert early is not None and early.is_explicit is True
    assert early.is_early_close is True
    assert early.calendar_source == "official_nse_calendar"
    # 09:15 / 14:00 Asia/Kolkata == 03:45 / 08:30 UTC
    assert early.open_utc == datetime(2024, 6, 5, 3, 45, tzinfo=timezone.utc)
    assert early.close_utc == datetime(2024, 6, 5, 8, 30, tzinfo=timezone.utc)

    normal = cal.session_for(date(2024, 6, 3))
    assert normal is not None and normal.is_early_close is False
    assert cal.session_for(date(2024, 6, 4)) is None  # holiday has no session


def test_calendar_import_validation_duplicates_and_conflicts(seeded_db):
    db = seeded_db
    bad = (
        "exchange,date,is_trading_day,open_time,close_time,is_early_close,holiday_name,calendar_source\n"
        "NSE,2024-06-03,true,,,,,operator_import\n"  # trading day without times
        "NSE,2024-06-04,false,09:15,15:30,,,operator_import\n"  # holiday with times
        "ZZZ,2024-06-05,true,09:15,15:30,,,operator_import\n"  # unknown exchange
    )
    report = import_calendar_csv(db, bad)
    assert report.imported == 0
    assert len(report.errors) == 3
    assert db.scalar(select(func.count()).select_from(MarketCalendar)) == 0

    first = import_calendar_csv(db, NSE_CALENDAR_CSV)
    assert first.imported == 3

    duplicate = import_calendar_csv(db, NSE_CALENDAR_CSV)
    assert duplicate.imported == 0 and duplicate.skipped == 3 and duplicate.conflicts == 0

    changed = NSE_CALENDAR_CSV.replace("15:30", "15:29")
    conflict = import_calendar_csv(db, changed)
    assert conflict.conflicts == 1 and conflict.updated == 0

    reconciled = import_calendar_csv(db, changed, update_existing=True)
    assert reconciled.updated == 1
    row = db.scalar(
        select(MarketCalendar).where(MarketCalendar.calendar_date == date(2024, 6, 3))
    )
    assert row.close_time == "15:29:00"


def test_calendar_preview_writes_nothing(seeded_db):
    db = seeded_db
    report = import_calendar_csv(db, NSE_CALENDAR_CSV, commit=False)
    db.rollback()
    assert report.preview is True
    assert report.imported == 3
    assert db.scalar(select(func.count()).select_from(MarketCalendar)) == 0

    committed = import_calendar_csv(db, NSE_CALENDAR_CSV)
    assert committed.preview is False and committed.imported == 3
    assert db.scalar(select(func.count()).select_from(MarketCalendar)) == 3


# --------------------------------------------------------------------------- #
# Timezone conversion and trading dates
# --------------------------------------------------------------------------- #


def test_timezone_conversion_kolkata_and_new_york():
    india = TradingCalendar(timezone_name="Asia/Kolkata")
    stamp = datetime(2024, 6, 3, 4, 0, tzinfo=timezone.utc)
    assert india.to_local(stamp).hour == 9  # 04:00 UTC -> 09:30 IST
    assert india.local_date(stamp) == date(2024, 6, 3)
    # 19:00 UTC on Jun 2 is already Jun 3 in IST
    assert india.local_date(datetime(2024, 6, 2, 19, 0, tzinfo=timezone.utc)) == date(2024, 6, 3)
    # naive wall time is interpreted in the exchange timezone
    assert india.to_utc(datetime(2024, 6, 3, 9, 15)) == datetime(2024, 6, 3, 3, 45, tzinfo=timezone.utc)

    us = TradingCalendar(timezone_name="America/New_York")
    # 01:00 UTC Jun 3 is still Jun 2 evening (EDT) in New York
    assert us.local_date(datetime(2024, 6, 3, 1, 0, tzinfo=timezone.utc)) == date(2024, 6, 2)
    assert us.to_utc(datetime(2024, 6, 3, 9, 30)) == datetime(2024, 6, 3, 13, 30, tzinfo=timezone.utc)


def test_date_only_bar_keeps_its_trading_date_in_western_timezones():
    us = TradingCalendar(timezone_name="America/New_York")
    bar = PriceBar(timestamp=datetime(2024, 6, 3, 0, 0, tzinfo=timezone.utc))
    # Midnight-UTC daily bars represent the trading date itself; converting to
    # New York must not shift them back to Sunday Jun 2.
    assert us.trading_date(bar) == date(2024, 6, 3)

    explicit = PriceBar(
        timestamp=datetime(2024, 6, 3, 16, 0, tzinfo=timezone.utc),
        trading_date=date(2024, 6, 3),
    )
    assert us.trading_date(explicit) == date(2024, 6, 3)


def test_instrument_detail_exposes_exchange_timezone(seeded_db, client):
    reliance = _reliance(seeded_db)
    response = client.get(f"/api/instruments/{reliance.id}")
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["exchange_code"] == "NSE"
    assert body["timezone"] == "Asia/Kolkata"


# --------------------------------------------------------------------------- #
# Identifiers: exchange-scoped tickers, ISIN rules, asset classes
# --------------------------------------------------------------------------- #


def test_same_ticker_on_two_exchanges_is_distinct_identity(seeded_db):
    db = seeded_db
    header = "ticker,name,exchange,isin,asset_type,country,currency\n"
    primary = import_instruments_csv(
        db, header + "DUALCO,Dual Listed Co,NSE,INE002A01018,equity,IN,INR\n"
    )
    assert primary.imported == 1
    # Same ticker, different exchange, ISIN omitted (ISIN is globally unique):
    # canonical identity is exchange + ticker, so this is a second instrument.
    secondary = import_instruments_csv(db, header + "DUALCO,Dual Listed Co,BSE,,equity,IN,INR\n")
    assert secondary.imported == 1
    rows = db.scalars(select(Instrument).where(Instrument.ticker == "DUALCO")).all()
    assert len(rows) == 2
    assert {row.exchange_id for row in rows} == {
        _nse(db).id,
        db.scalar(select(Exchange).where(Exchange.code == "BSE")).id,
    }


def test_asset_classes_and_isin_format_validation(seeded_db):
    db = seeded_db
    header = "ticker,name,exchange,isin,asset_type,country,currency\n"
    report = import_instruments_csv(
        db,
        header
        + "TESTETF,Test ETF,NSE,,etf,IN,INR\n"
        + "USDINR,USD INR Reference,NSE,,fx,IN,INR\n"
        + "TESTGOLD,Test Gold Reference,BSE,,commodity,IN,INR\n"
        + "BADISIN,Bad Isin Co,NSE,INE002A0101,equity,IN,INR\n"  # 11 chars
        + "BADISIN2,Bad Isin Co 2,NSE,INE002A0101X,equity,IN,INR\n"  # non-digit check char
        + "CRYPTO1,Unsupported Asset,NSE,,crypto,IN,INR\n"  # no reliable source configured
    )
    assert report.imported == 3
    assert report.by_asset_type == {"etf": 1, "fx": 1, "commodity": 1}
    assert report.conflicts == 0
    assert len(report.errors) == 3
    joined = " ".join(report.errors).lower()
    assert joined.count("isin") == 2
    assert "asset_type" in joined


# --------------------------------------------------------------------------- #
# Preview endpoints: instruments and prices commit nothing
# --------------------------------------------------------------------------- #


def test_instrument_preview_then_commit(seeded_db, client):
    csv_text = "ticker,name,exchange,asset_type,country,currency\nPREVCO,Preview Co,NSE,equity,IN,INR\n"
    preview = client.post("/api/instruments/import/preview", json={"csv": csv_text})
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["preview"] is True and body["imported"] == 1
    assert seeded_db.scalar(select(Instrument).where(Instrument.ticker == "PREVCO")) is None

    committed = client.post("/api/instruments/import", json={"csv": csv_text})
    assert committed.status_code == 200, committed.text
    assert committed.json()["preview"] is False
    assert committed.json()["imported"] == 1
    assert seeded_db.scalar(select(Instrument).where(Instrument.ticker == "PREVCO")) is not None


def test_price_preview_writes_no_bars_or_issues(seeded_db, client):
    reliance = _reliance(seeded_db)
    csv_text = "timestamp,open,high,low,close,volume\n2024-06-03,100,101,99,100,1000\n"
    preview = client.post(
        f"/api/instruments/{reliance.id}/prices/import/preview", json={"csv": csv_text}
    )
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["preview"] is True and body["imported"] == 1
    assert seeded_db.scalar(select(func.count()).select_from(PriceBar)) == 0
    assert seeded_db.scalar(select(func.count()).select_from(PriceDataIssue)) == 0

    committed = client.post(f"/api/instruments/{reliance.id}/prices/import", json={"csv": csv_text})
    assert committed.status_code == 200, committed.text
    assert committed.json()["imported"] == 1
    seeded_db.expire_all()
    assert seeded_db.scalar(select(func.count()).select_from(PriceBar)) == 1


# --------------------------------------------------------------------------- #
# Data-quality reporting uses the explicit calendar when present
# --------------------------------------------------------------------------- #


def test_holiday_bar_is_suspect_and_missing_days_use_official_calendar(seeded_db):
    db = seeded_db
    reliance = _reliance(db)
    import_calendar_csv(db, NSE_CALENDAR_CSV)

    report = import_prices_csv(
        db,
        reliance,
        "timestamp,open,high,low,close,volume,adj_close\n"
        "2024-06-03,100,101,99,100,1000,100\n"
        "2024-06-04,100,101,99,100,1000,100\n"  # explicit NSE holiday
        "2024-06-05,100,102,99,101,1000,101\n",
    )
    assert report.imported == 3
    holiday_bar = db.scalar(
        select(PriceBar).where(PriceBar.trading_date == date(2024, 6, 4))
    )
    assert holiday_bar.validation_status == "SUSPECT"
    assert "NON_TRADING_SESSION" in holiday_bar.quality_flags
    issue = db.scalar(select(PriceDataIssue).where(PriceDataIssue.issue_code == "NON_TRADING_SESSION"))
    assert issue is not None

    summary = market_quality_summary(db, get_settings())
    quality = next(item for item in summary.instruments if item.instrument_id == reliance.id)
    # Jun 3 + Jun 5 are the only expected sessions in range; the Jun 4 holiday
    # is not counted as a missing business day.
    assert quality.missing_business_days == 0
    assert quality.calendar_basis == "official_calendar"
    assert quality.calendar_fully_verified is True


def test_quality_without_calendar_reports_weekday_fallback(seeded_db):
    db = seeded_db
    reliance = _reliance(db)
    import_prices_csv(
        db,
        reliance,
        "timestamp,open,high,low,close,volume,adj_close\n"
        "2024-06-03,100,101,99,100,1000,100\n"
        "2024-06-05,100,102,99,101,1000,101\n",
    )
    summary = market_quality_summary(db, get_settings())
    quality = next(item for item in summary.instruments if item.instrument_id == reliance.id)
    assert quality.calendar_basis == "weekday_fallback"
    assert quality.calendar_fully_verified is False
    # Without explicit holidays Jun 4 (Tue) counts as an expected, missing session.
    assert quality.missing_business_days == 1


# --------------------------------------------------------------------------- #
# Provider runs: failure/success states persisted, coverage reflects them
# --------------------------------------------------------------------------- #


class _StubProvider:
    key = "yahoo"
    display_name = "Stub provider (test)"

    def __init__(self, *, fail: bool = False, points: list | None = None):
        self.capabilities = PriceProviderCapabilities(
            realtime=False,
            delayed=True,
            historical=True,
            restricted=True,
            access_type="unofficial_public_endpoint",
            licensing_note="test stub",
            supported_exchanges=["NASDAQ"],
        )
        self._fail = fail
        self._points = points or []

    async def fetch_ohlcv(self, symbol, *, interval="1d", start=None, end=None):
        if self._fail:
            raise RuntimeError("stub provider exploded")
        return list(self._points)


def test_failed_empty_and_successful_provider_runs_are_persisted(seeded_db):
    from app.connectors.prices import PricePoint
    from app.core.errors import ValidationFailure

    db = seeded_db
    reliance = _reliance(db)

    # Empty provider responses are an explicit failure, never silent success.
    empty_service = PriceIngestionService(db, get_settings(), provider=_StubProvider())
    with pytest.raises(ValidationFailure):
        asyncio.run(empty_service.fetch_and_store(reliance))
    db.expire_all()
    runs = db.scalars(select(PriceProviderRun)).all()
    assert len(runs) == 1
    assert runs[0].provider_key == "yahoo"
    assert runs[0].status == "failed"
    assert runs[0].records_received == 0 and runs[0].records_stored == 0
    assert runs[0].error

    point = PricePoint(
        timestamp=datetime(2024, 6, 3, tzinfo=timezone.utc),
        open=100.0, high=101.0, low=99.0, close=100.0, adj_close=100.0, volume=1000.0,
    )
    ok_service = PriceIngestionService(db, get_settings(), provider=_StubProvider(points=[point]))
    assert asyncio.run(ok_service.fetch_and_store(reliance)) == 1
    db.expire_all()
    runs = db.scalars(select(PriceProviderRun)).all()
    success = next(run for run in runs if run.status == "success")
    assert success.records_received == 1 and success.records_stored == 1
    assert success.error is None
    assert success.capabilities["access_type"] == "unofficial_public_endpoint"

    failing_service = PriceIngestionService(db, get_settings(), provider=_StubProvider(fail=True))
    with pytest.raises(RuntimeError, match="stub provider exploded"):
        asyncio.run(failing_service.fetch_and_store(reliance))
    db.expire_all()
    runs = db.scalars(select(PriceProviderRun)).all()
    assert len(runs) == 3
    failed = [run for run in runs if run.status == "failed"]
    assert any("stub provider exploded" in (run.error or "") for run in failed)


def test_coverage_endpoint_reports_stored_counts_and_provider_states(seeded_db, client):
    response = client.get("/api/markets/coverage")
    assert response.status_code == 200, response.text
    body = response.json()
    assert "not full-market coverage" in body["note"]

    by_code = {row["code"]: row for row in body["exchanges"]}
    # Registry entries with no imported universe honestly report zero coverage.
    assert by_code["HKEX"]["active_instruments"] == 0
    assert by_code["HKEX"]["real_instruments_with_prices"] == 0
    assert by_code["HKEX"]["missing_real_price_data"] == 0
    assert by_code["NSE"]["active_instruments"] >= 11
    assert by_code["NSE"]["missing_real_price_data"] == by_code["NSE"]["active_instruments"]
    assert by_code["NSE"]["timezone"] == "Asia/Kolkata"
    assert by_code["NASDAQ"]["timezone"] == "America/New_York"

    providers = {row["key"]: row for row in body["price_providers"]}
    yahoo = providers["yahoo"]
    assert yahoo["realtime"] is False and yahoo["delayed"] is True
    assert yahoo["state"] in {"DISABLED", "OPT_IN_ENABLED_NOT_PROBED"}
    india = providers["india_exchange_prices"]
    assert india["restricted"] is True
    assert india["state"] == "REQUIRES_AUTHORIZATION"
    assert india["supported_exchanges"] == ["NSE", "BSE"]


def test_coverage_reflects_last_failed_provider_attempt(seeded_db, client):
    reliance = _reliance(seeded_db)
    service = PriceIngestionService(seeded_db, get_settings(), provider=_StubProvider(fail=True))
    with pytest.raises(RuntimeError):
        asyncio.run(service.fetch_and_store(reliance))

    response = client.get("/api/markets/coverage")
    assert response.status_code == 200, response.text
    providers = {row["key"]: row for row in response.json()["price_providers"]}
    yahoo = providers["yahoo"]
    assert yahoo["state"] == "FAILED_LAST_ATTEMPT"
    assert yahoo["last_status"] == "failed"
    assert "stub provider exploded" in (yahoo["last_error"] or "")


def test_calendar_api_endpoints(seeded_db, client):
    preview = client.post(
        "/api/markets/calendars/import/preview",
        json={"csv": NSE_CALENDAR_CSV, "update_existing": False},
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()["preview"] is True and preview.json()["imported"] == 3

    committed = client.post(
        "/api/markets/calendars/import",
        json={"csv": NSE_CALENDAR_CSV, "update_existing": False},
    )
    assert committed.status_code == 200, committed.text
    assert committed.json()["imported"] == 3

    rows = client.get("/api/markets/calendars/NSE?from_date=2024-06-03&to_date=2024-06-05")
    assert rows.status_code == 200, rows.text
    body = rows.json()
    assert len(body) == 3
    holiday = next(row for row in body if row["calendar_date"] == "2024-06-04")
    assert holiday["is_trading_day"] is False
    assert holiday["calendar_source"] == "official_nse_calendar"
    early = next(row for row in body if row["calendar_date"] == "2024-06-05")
    assert early["is_early_close"] is True

    session = client.get("/api/markets/calendars/NSE/session?date=2024-06-05")
    assert session.status_code == 200, session.text
    session_body = session.json()
    assert session_body["is_trading_day"] is True
    assert session_body["is_early_close"] is True
    assert session_body["is_explicit"] is True
    assert session_body["calendar_fully_verified"] is True
    assert session_body["timezone"] == "Asia/Kolkata"

    fallback = client.get("/api/markets/calendars/NSE/session?date=2024-06-10")
    assert fallback.status_code == 200, fallback.text
    fallback_body = fallback.json()
    assert fallback_body["calendar_source"] == "weekday_fallback"
    assert fallback_body["is_explicit"] is False
    assert fallback_body["calendar_fully_verified"] is False
    assert fallback_body["open_local"] is None

    assert client.get("/api/markets/calendars/ZZZ/session?date=2024-06-03").status_code == 404
    bad_range = client.get("/api/markets/calendars/NSE?from_date=2024-06-05&to_date=2024-06-03")
    assert bad_range.status_code == 422
