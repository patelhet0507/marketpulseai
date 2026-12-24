"""Instrument master CSV: validation, duplicates, conflicts, lifecycle and listings."""

from __future__ import annotations

from sqlalchemy import select

from app.models.market import Instrument, InstrumentListing
from app.services.imports import import_instruments_csv

HEADER = "ticker,name,exchange,asset_type,status,country,currency,provider_symbols,listings,parent_ticker,parent_exchange,is_benchmark\n"
MASTER = HEADER + (
    "TESTSUB,Test Subsidiary Ltd,NSE,equity,unverified,IN,INR,yahoo:TESTSUB.NS|nse:TESTSUB,BSE:500001,RELIANCE,NSE,false\n"
    "TESTIDX,Test Benchmark Index,NSE,index,active,IN,INR,yahoo:^TESTIDX,,,,true\n"
)


def test_valid_master_import(seeded_db):
    db = seeded_db
    report = import_instruments_csv(db, MASTER)
    assert report.imported == 2
    assert report.errors == []
    assert report.by_asset_type == {"equity": 1, "index": 1}
    assert report.by_status == {"unverified": 1, "active": 1}

    parent = db.scalar(select(Instrument).where(Instrument.ticker == "RELIANCE"))
    subsidiary = db.scalar(select(Instrument).where(Instrument.ticker == "TESTSUB"))
    assert subsidiary.parent_instrument_id == parent.id
    assert subsidiary.status == "unverified"
    assert subsidiary.is_active is True
    assert subsidiary.provider_symbols == {"yahoo": "TESTSUB.NS", "nse": "TESTSUB"}

    listing = db.scalar(select(InstrumentListing).where(InstrumentListing.instrument_id == subsidiary.id))
    assert listing is not None and listing.ticker == "500001"

    index = db.scalar(select(Instrument).where(Instrument.ticker == "TESTIDX"))
    assert index.asset_type == "index"
    assert index.meta["is_index"] is True
    assert index.meta["is_benchmark"] is True


def test_duplicate_then_conflict_then_update(seeded_db):
    db = seeded_db
    import_instruments_csv(db, MASTER)
    original = db.scalar(select(Instrument).where(Instrument.ticker == "TESTSUB"))
    original_id = original.id

    duplicate = import_instruments_csv(db, MASTER)
    assert duplicate.imported == 0
    assert duplicate.skipped == 2
    assert duplicate.conflicts == 0

    conflicting_csv = HEADER + "TESTSUB,Totally Different Company,NSE,equity,active,IN,INR,,,,,\n"
    conflict = import_instruments_csv(db, conflicting_csv)
    assert conflict.conflicts == 1
    assert conflict.imported == 0
    assert any("update_existing" in error for error in conflict.errors)

    reconciled = import_instruments_csv(
        db,
        HEADER + "TESTSUB,Test Subsidiary Ltd,NSE,equity,active,IN,INR,nse:NEWSYMBOL,,,,\n",
        update_existing=True,
    )
    assert reconciled.updated == 1
    db.expire_all()
    updated = db.get(Instrument, original_id)
    assert updated.id == original_id  # IDs and relationships preserved
    assert updated.status == "active"
    assert updated.provider_symbols["nse"] == "NEWSYMBOL"
    assert updated.provider_symbols["yahoo"] == "TESTSUB.NS"


def test_invalid_rows_are_reported(seeded_db):
    db = seeded_db
    invalid = HEADER + (
        "bad ticker!,Bad Ticker Ltd,NSE\n"
        "BADTYPE,Bad Type Ltd,NSE,not_a_type\n"
        "BADSTAT,Bad Status Ltd,NSE,equity,weird_status\n"
        "BADCTRY,Bad Country Ltd,NSE,equity,active,IND\n"
        "BADCUR,Bad Currency Ltd,NSE,equity,active,IN,RUPEES\n"
        "NOEXCH,No Exchange Ltd,ZZZ\n"
    )
    report = import_instruments_csv(db, invalid)
    assert report.imported == 0
    assert report.rows == 6
    assert len(report.errors) == 6
    joined = " ".join(report.errors).lower()
    for fragment in ("ticker", "asset_type", "status", "country", "currency", "exchange"):
        assert fragment in joined

    bad_isin = import_instruments_csv(db, "ticker,name,exchange,isin\nBADISIN,Bad Isin Ltd,NSE,123\n")
    assert bad_isin.imported == 0
    assert "isin" in bad_isin.errors[0].lower()


def test_isin_conflict_between_instruments(seeded_db):
    db = seeded_db
    isin_header = "ticker,name,exchange,isin\n"
    first = import_instruments_csv(db, isin_header + "ISINCO1,Isin Company One,NSE,INE002A01018\n")
    assert first.imported == 1
    second = import_instruments_csv(db, isin_header + "ISINCO2,Isin Company Two,NSE,INE002A01018\n")
    assert second.imported == 0
    assert second.conflicts == 1
    assert "ISIN" in second.errors[0]
