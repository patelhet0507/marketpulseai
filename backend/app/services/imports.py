"""CSV import for instruments and price bars.

This is the fully-free data path: any OHLCV export (broker, exchange archive,
Kaggle dataset, spreadsheet) can be imported without a paid API. Imports are
validated row by row, duplicates are skipped, and synthetic flags are preserved
rather than silently dropped.

Expected columns

instruments:
    ticker,name,exchange,isin,sector,industry,country,currency,aliases,yahoo_symbol
    - ticker and name are required
    - exchange falls back to the request's default exchange code
    - aliases are separated by '|' or ';'

prices (per instrument):
    timestamp,open,high,low,close,volume,adj_close,source,is_synthetic
    - timestamp accepts ISO-8601 (recommended, UTC) or YYYY-MM-DD
    - date-only values are treated as 00:00 UTC
    - OHLC values must be positive and internally consistent
"""

from __future__ import annotations

import csv
import io
import math
import re
from collections import Counter
from datetime import date, datetime, time, timezone

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.db.base import utcnow
from app.models.market import Exchange, Instrument, InstrumentListing, MarketCalendar, PriceBar
from app.schemas.market import ImportReport
from app.services.entities import normalize_company_name
from app.services.market_quality import (
    assess_bar,
    exchange_timezone,
    record_price_issue,
    trading_date_for,
)
from app.services.trading_calendar import TradingCalendar

ASSET_TYPES = {"equity", "index", "etf", "adr", "gdr", "bond", "fund", "commodity", "fx", "other"}
INSTRUMENT_STATUSES = {"active", "inactive", "delisted", "unverified"}
_TICKER_RE = re.compile(r"^[A-Z0-9.^_\-]{1,32}$")
_COUNTRY_RE = re.compile(r"^[A-Z]{2}$")
_CURRENCY_RE = re.compile(r"^[A-Z]{3}$")
_ISIN_RE = re.compile(r"^[A-Z]{2}[A-Z0-9]{9}[0-9]$")


def _truthy(value: object) -> bool:
    return str(value or "").strip().lower() in {"1", "true", "yes", "y"}


def _parse_pairs(value: str, *, field: str) -> dict[str, str]:
    """Parse 'yahoo:AAPL|nse:AAPL' into {'yahoo': 'AAPL', 'nse': 'AAPL'}."""
    pairs: dict[str, str] = {}
    for chunk in re.split(r"[|;]", value or ""):
        chunk = chunk.strip()
        if not chunk:
            continue
        if ":" not in chunk:
            raise ValueError(f"{field} entries must look like provider:symbol (got {chunk!r})")
        key, symbol = chunk.split(":", 1)
        key, symbol = key.strip().lower(), symbol.strip()
        if not key or not symbol:
            raise ValueError(f"invalid {field} entry {chunk!r}")
        pairs[key] = symbol
    return pairs


def _parse_listings(value: str) -> list[tuple[str, str]]:
    listings: list[tuple[str, str]] = []
    for chunk in re.split(r"[|;]", value or ""):
        chunk = chunk.strip()
        if not chunk:
            continue
        if ":" not in chunk:
            raise ValueError(f"listings entries must look like EXCHANGE:TICKER (got {chunk!r})")
        exchange, ticker = chunk.split(":", 1)
        listings.append((exchange.strip().upper(), ticker.strip().upper()))
    return listings


def _would_create_parent_cycle(db: Session, instrument_id: str, parent_id: str) -> bool:
    seen: set[str] = set()
    current: str | None = parent_id
    while current and current not in seen:
        if current == instrument_id:
            return True
        seen.add(current)
        current = db.scalar(select(Instrument.parent_instrument_id).where(Instrument.id == current))
    return False

MAX_INSTRUMENT_ROWS = 5000
MAX_PRICE_ROWS = 100_000
MAX_CALENDAR_ROWS = 50_000


def _clean(value: object) -> str:
    return str(value).strip() if value is not None else ""


def _stamp_key(value: datetime) -> str:
    aware = value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    return aware.astimezone(timezone.utc).isoformat()


def parse_timestamp(value: str) -> datetime:
    text = (value or "").strip()
    if not text:
        raise ValueError("missing timestamp")
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        try:
            parsed = datetime.strptime(text, "%Y-%m-%d")
        except ValueError as exc:
            raise ValueError(f"invalid timestamp {text!r}") from exc
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def _float(value: str, field: str, *, required: bool = True) -> float | None:
    text = _clean(value)
    if not text:
        if required:
            raise ValueError(f"missing {field}")
        return None
    try:
        number = float(text)
    except ValueError as exc:
        raise ValueError(f"invalid {field}: {text!r}") from exc
    if not math.isfinite(number):
        raise ValueError(f"non-finite {field}")
    return number


def import_instruments_csv(
    db: Session,
    csv_text: str,
    default_exchange_code: str | None = None,
    update_existing: bool = False,
    *,
    commit: bool = True,
) -> ImportReport:
    reader = csv.DictReader(io.StringIO(csv_text))
    fields = {str(f).strip().lower() for f in (reader.fieldnames or []) if f}
    if not fields:
        return ImportReport(kind="instruments", rows=0, imported=0, skipped=0, errors=["CSV is empty"])
    missing = {"ticker", "name"} - fields
    if missing:
        return ImportReport(
            kind="instruments", rows=0, imported=0, skipped=0,
            errors=[f"missing required column(s): {sorted(missing)}"],
        )

    exchanges = {exchange.code.upper(): exchange for exchange in db.scalars(select(Exchange)).all()}
    # Preview must write nothing. Per-row savepoints alone are not enough: on
    # SQLite releasing the outermost savepoint commits the transaction, so an
    # outer savepoint is rolled back explicitly when commit=False.
    preview_tx = db.begin_nested() if not commit else None
    imported = updated = skipped = conflicts = rows = 0
    errors: list[str] = []
    warnings: list[str] = []
    imported_ids: list[str] = []
    asset_counts: Counter[str] = Counter()
    status_counts: Counter[str] = Counter()

    for line_no, row in enumerate(reader, start=2):
        if rows >= MAX_INSTRUMENT_ROWS:
            errors.append(f"row limit reached ({MAX_INSTRUMENT_ROWS}); remaining rows ignored")
            break
        rows += 1
        try:
            ticker = _clean(row.get("ticker")).upper()
            name = _clean(row.get("name"))
            exchange_code = (_clean(row.get("exchange")) or _clean(default_exchange_code)).upper()
            exchange = exchanges.get(exchange_code)
            if not ticker or not _TICKER_RE.match(ticker):
                raise ValueError(f"invalid ticker {ticker!r} (allowed: A-Z 0-9 . ^ _ -)")
            if not name:
                raise ValueError("name is required")
            if exchange is None:
                raise ValueError(f"unknown exchange {exchange_code!r} (import exchanges first)")

            asset_type = _clean(row.get("asset_type")).lower() or "equity"
            if asset_type not in ASSET_TYPES:
                raise ValueError(f"invalid asset_type {asset_type!r}; allowed {sorted(ASSET_TYPES)}")
            status = _clean(row.get("status")).lower() or "active"
            if status not in INSTRUMENT_STATUSES:
                raise ValueError(f"invalid status {status!r}; allowed {sorted(INSTRUMENT_STATUSES)}")
            country = (_clean(row.get("country")) or exchange.country).upper()
            if not _COUNTRY_RE.match(country):
                raise ValueError(f"invalid country {country!r} (ISO 3166-1 alpha-2 expected)")
            currency = (_clean(row.get("currency")) or exchange.currency).upper()
            if not _CURRENCY_RE.match(currency):
                raise ValueError(f"invalid currency {currency!r} (ISO 4217 expected)")
            isin = _clean(row.get("isin")).upper() or None
            if isin and not _ISIN_RE.match(isin):
                raise ValueError(f"invalid ISIN {isin!r} (expected 12 characters, e.g. INE002A01018)")
            aliases = [
                alias.strip()
                for alias in re.split(r"[|;]", _clean(row.get("aliases")))
                if alias.strip()
            ][:20]
            provider_symbols = _parse_pairs(_clean(row.get("provider_symbols")), field="provider_symbols")
            if _clean(row.get("yahoo_symbol")):
                provider_symbols.setdefault("yahoo", _clean(row.get("yahoo_symbol")))
            listings = _parse_listings(_clean(row.get("listings")))
            meta: dict = {}
            if _truthy(row.get("is_benchmark")):
                meta["is_benchmark"] = True
            if asset_type == "index":
                meta["is_index"] = True
            is_active = status in {"active", "unverified"}

            existing = db.scalar(
                select(Instrument).where(
                    Instrument.exchange_id == exchange.id, Instrument.ticker == ticker
                )
            )
            if existing is not None:
                conflict_reasons = []
                if isin and existing.isin and isin != existing.isin:
                    conflict_reasons.append(f"ISIN {isin} != existing {existing.isin}")
                if name and normalize_company_name(name) != normalize_company_name(existing.name):
                    conflict_reasons.append(f"name {name!r} != existing {existing.name!r}")
                if conflict_reasons and not update_existing:
                    conflicts += 1
                    errors.append(
                        f"row {line_no}: conflicting mapping for {exchange_code}:{ticker} "
                        f"({'; '.join(conflict_reasons)}). Pass update_existing=true to reconcile."
                    )
                    continue
                if update_existing:
                    with db.begin_nested():
                        if name:
                            existing.name = name[:255]
                        if isin and not existing.isin:
                            existing.isin = isin
                        existing.sector = _clean(row.get("sector"))[:128] or existing.sector
                        existing.industry = _clean(row.get("industry"))[:128] or existing.industry
                        existing.country = country
                        existing.currency = currency
                        existing.asset_type = asset_type
                        existing.status = status
                        existing.is_active = is_active
                        existing.aliases = sorted({*(existing.aliases or []), *aliases})[:20]
                        existing.provider_symbols = {
                            **(existing.provider_symbols or {}), **provider_symbols
                        }
                        existing.meta = {**(existing.meta or {}), **meta}
                        db.flush()
                    updated += 1
                    asset_counts[asset_type] += 1
                    status_counts[status] += 1
                else:
                    skipped += 1
                continue

            if isin and db.scalar(select(Instrument.id).where(Instrument.isin == isin)):
                conflicts += 1
                errors.append(f"row {line_no}: ISIN {isin} already belongs to another instrument")
                continue

            parent_id = None
            parent_ticker = _clean(row.get("parent_ticker")).upper()
            if parent_ticker:
                parent_exchange = (_clean(row.get("parent_exchange")) or exchange_code).upper()
                parent_exchange_row = exchanges.get(parent_exchange)
                if parent_exchange_row is None:
                    warnings.append(f"row {line_no}: parent exchange {parent_exchange!r} unknown; parent not linked")
                else:
                    parent = db.scalar(
                        select(Instrument).where(
                            Instrument.exchange_id == parent_exchange_row.id,
                            Instrument.ticker == parent_ticker,
                        )
                    )
                    if parent is None:
                        warnings.append(
                            f"row {line_no}: parent {parent_exchange}:{parent_ticker} not found; parent not linked"
                        )
                    else:
                        parent_id = parent.id

            instrument = Instrument(
                ticker=ticker,
                name=name[:255],
                exchange_id=exchange.id,
                isin=isin,
                sector=_clean(row.get("sector"))[:128] or None,
                industry=_clean(row.get("industry"))[:128] or None,
                country=country,
                currency=currency,
                aliases=aliases,
                is_active=is_active,
                status=status,
                asset_type=asset_type,
                provider_symbols=provider_symbols,
                parent_instrument_id=parent_id,
                meta=meta,
            )
            with db.begin_nested():
                db.add(instrument)
                db.flush()
                for listing_exchange, listing_ticker in listings:
                    listing_exchange_row = exchanges.get(listing_exchange)
                    if listing_exchange_row is None:
                        warnings.append(f"row {line_no}: listing exchange {listing_exchange} unknown; skipped")
                        continue
                    if listing_exchange_row.id == exchange.id and listing_ticker == ticker:
                        continue
                    duplicate_listing = db.scalar(
                        select(InstrumentListing.id).where(
                            InstrumentListing.exchange_id == listing_exchange_row.id,
                            InstrumentListing.ticker == listing_ticker,
                        )
                    )
                    if duplicate_listing:
                        warnings.append(
                            f"row {line_no}: listing {listing_exchange}:{listing_ticker} already exists; skipped"
                        )
                        continue
                    db.add(
                        InstrumentListing(
                            instrument_id=instrument.id,
                            exchange_id=listing_exchange_row.id,
                            ticker=listing_ticker,
                            listing_type="cross",
                            is_primary=False,
                        )
                    )
            imported += 1
            imported_ids.append(instrument.id)
            asset_counts[asset_type] += 1
            status_counts[status] += 1
        except IntegrityError as exc:
            conflicts += 1
            errors.append(f"row {line_no}: database constraint: {str(exc.orig)[:160]}")
        except Exception as exc:
            errors.append(f"row {line_no}: {exc}")

    if preview_tx is not None:
        preview_tx.rollback()
    elif commit:
        db.commit()
    if skipped:
        warnings.append(f"{skipped} row(s) skipped because the instrument already exists")
    if conflicts:
        warnings.append(f"{conflicts} conflicting row(s) were not applied")
    return ImportReport(
        kind="instruments",
        preview=not commit,
        rows=rows,
        imported=imported,
        updated=updated,
        skipped=skipped,
        conflicts=conflicts,
        errors=errors[:50],
        warnings=warnings[:50],
        imported_ids=imported_ids[:50] if commit else [],
        by_asset_type=dict(asset_counts),
        by_status=dict(status_counts),
    )


def import_calendar_csv(
    db: Session,
    csv_text: str,
    *,
    update_existing: bool = False,
    commit: bool = True,
) -> ImportReport:
    """Import explicit exchange sessions without generating holiday data."""
    reader = csv.DictReader(io.StringIO(csv_text))
    fields = {str(field).strip().lower() for field in (reader.fieldnames or []) if field}
    required = {"exchange", "date", "is_trading_day"}
    if not fields:
        return ImportReport(kind="calendar", preview=not commit, rows=0, imported=0, skipped=0, errors=["CSV is empty"])
    if missing := required - fields:
        return ImportReport(
            kind="calendar", preview=not commit, rows=0, imported=0, skipped=0,
            errors=[f"missing required column(s): {sorted(missing)}"],
        )

    exchanges = {row.code.upper(): row for row in db.scalars(select(Exchange)).all()}
    preview_tx = db.begin_nested() if not commit else None
    counters = {"rows": 0, "imported": 0, "updated": 0, "skipped": 0, "conflicts": 0}
    errors: list[str] = []
    warnings: list[str] = []
    seen: set[tuple[str, date]] = set()
    noted_sources: set[str] = set()

    def parse_bool(raw: object, field: str) -> bool:
        value = _clean(raw).lower()
        if value in {"1", "true", "yes", "y"}:
            return True
        if value in {"0", "false", "no", "n"}:
            return False
        raise ValueError(f"{field} must be true/false or 1/0")

    def parse_time(raw: object, field: str) -> str | None:
        value = _clean(raw)
        if not value:
            return None
        try:
            return time.fromisoformat(value).isoformat(timespec="seconds")
        except ValueError as exc:
            raise ValueError(f"invalid {field} {value!r}; expected local HH:MM or HH:MM:SS") from exc

    for line_no, row in enumerate(reader, start=2):
        if counters["rows"] >= MAX_CALENDAR_ROWS:
            errors.append(f"row limit reached ({MAX_CALENDAR_ROWS}); remaining rows ignored")
            break
        counters["rows"] += 1
        try:
            code = _clean(row.get("exchange")).upper()
            exchange = exchanges.get(code)
            if exchange is None:
                raise ValueError(f"unknown exchange {code!r}; import/use an existing exchange registry entry")
            day_value = date.fromisoformat(_clean(row.get("date")))
            is_trading = parse_bool(row.get("is_trading_day"), "is_trading_day")
            opens = parse_time(row.get("open_time"), "open_time")
            closes = parse_time(row.get("close_time"), "close_time")
            early = parse_bool(row.get("is_early_close"), "is_early_close") if _clean(row.get("is_early_close")) else False
            if is_trading and (not opens or not closes):
                raise ValueError("trading session rows require both open_time and close_time in exchange-local time")
            if not is_trading and (opens or closes or early):
                raise ValueError("holiday/non-trading rows must not specify session times or early close")
            if opens and closes and time.fromisoformat(closes) <= time.fromisoformat(opens):
                raise ValueError("close_time must be after open_time")
            source = _clean(row.get("calendar_source")) or "operator_import"
            if len(source) > 64:
                raise ValueError("calendar_source must be 64 characters or fewer")
            holiday_name = _clean(row.get("holiday_name"))[:128] or None
            note = _clean(row.get("note"))[:2000] or None
            key = (exchange.id, day_value)
            if key in seen:
                counters["skipped"] += 1
                warnings.append(f"row {line_no}: duplicate exchange/date within CSV skipped")
                continue
            seen.add(key)
            if source not in noted_sources:
                noted_sources.add(source)
                warnings.append(f"Calendar source {source!r} is user-supplied metadata and has not been independently verified")

            existing = db.scalar(select(MarketCalendar).where(
                MarketCalendar.exchange_id == exchange.id,
                MarketCalendar.calendar_date == day_value,
            ))
            values = {
                "is_trading_day": is_trading,
                "open_time": opens,
                "close_time": closes,
                "holiday_name": holiday_name,
                "note": note,
                "is_early_close": early,
                "calendar_source": source,
            }
            if existing is not None:
                unchanged = all(getattr(existing, field) == value for field, value in values.items())
                if unchanged:
                    counters["skipped"] += 1
                    continue
                if not update_existing:
                    counters["conflicts"] += 1
                    errors.append(f"row {line_no}: exchange/date already has calendar data; pass update_existing=true to reconcile")
                    continue
                with db.begin_nested():
                    for field, value in values.items():
                        setattr(existing, field, value)
                    db.flush()
                counters["updated"] += 1
                continue

            with db.begin_nested():
                db.add(MarketCalendar(
                    exchange_id=exchange.id,
                    calendar_date=day_value,
                    **values,
                ))
                db.flush()
            counters["imported"] += 1
        except IntegrityError as exc:
            errors.append(f"row {line_no}: database constraint: {str(exc.orig)[:160]}")
        except Exception as exc:
            errors.append(f"row {line_no}: {exc}")

    if preview_tx is not None:
        preview_tx.rollback()
    elif commit:
        db.commit()
    return ImportReport(
        kind="calendar", preview=not commit,
        rows=counters["rows"], imported=counters["imported"], updated=counters["updated"],
        skipped=counters["skipped"], conflicts=counters["conflicts"],
        errors=errors[:50], warnings=warnings[:50],
    )


def import_prices_csv(
    db: Session,
    instrument: Instrument,
    csv_text: str,
    jump_threshold: float = 0.35,
    *,
    commit: bool = True,
    notify_quality_alerts: bool = True,
) -> ImportReport:
    reader = csv.DictReader(io.StringIO(csv_text))
    fields = {str(f).strip().lower() for f in (reader.fieldnames or []) if f}
    if not fields:
        return ImportReport(kind="prices", rows=0, imported=0, skipped=0, errors=["CSV is empty"])
    if "timestamp" not in fields and "date" not in fields:
        return ImportReport(
            kind="prices", rows=0, imported=0, skipped=0,
            errors=["missing timestamp column (use 'timestamp' or 'date')"],
        )
    missing = {"open", "high", "low", "close"} - fields
    if missing:
        return ImportReport(
            kind="prices", rows=0, imported=0, skipped=0,
            errors=[f"missing required column(s): {sorted(missing)}"],
        )

    existing = {
        _stamp_key(ts)
        for ts in db.scalars(
            select(PriceBar.timestamp).where(
                PriceBar.instrument_id == instrument.id, PriceBar.interval == "1d"
            )
        ).all()
    }
    tz = exchange_timezone(db, instrument)
    calendar = TradingCalendar.for_instrument(db, instrument)
    previous_close = db.scalar(
        select(PriceBar.close)
        .where(PriceBar.instrument_id == instrument.id, PriceBar.interval == "1d")
        .order_by(PriceBar.timestamp.desc())
        .limit(1)
    )
    pending: list[PriceBar] = []
    seen: set[str] = set()
    errors: list[str] = []
    warnings: list[str] = []
    skipped = rows = synthetic_rows = suspect_rows = rejected_rows = 0
    collected_at = utcnow()
    preview_tx = db.begin_nested() if not commit else None

    for line_no, row in enumerate(reader, start=2):
        if rows >= MAX_PRICE_ROWS:
            errors.append(f"row limit reached ({MAX_PRICE_ROWS}); remaining rows ignored")
            break
        rows += 1
        try:
            row_ticker = _clean(row.get("ticker")).upper()
            if row_ticker and row_ticker != instrument.ticker.upper():
                raise ValueError(
                    f"ticker {row_ticker!r} does not match instrument {instrument.ticker!r}"
                )
            raw_stamp = _clean(row.get("timestamp")) or _clean(row.get("date"))
            stamp = parse_timestamp(raw_stamp)
            date_only = len(raw_stamp) == 10
            key = _stamp_key(stamp)
            if key in existing or key in seen:
                skipped += 1
                continue
            open_ = _float(row.get("open", ""), "open")
            high = _float(row.get("high", ""), "high")
            low = _float(row.get("low", ""), "low")
            close = _float(row.get("close", ""), "close")
            assert open_ is not None and high is not None and low is not None and close is not None
            volume = _float(row.get("volume", ""), "volume", required=False)
            adj_close = _float(row.get("adj_close", ""), "adj_close", required=False)
            is_synthetic = _clean(row.get("is_synthetic")).lower() in {"1", "true", "yes"}
            source = _clean(row.get("source")) or "csv-import"
            row_currency = _clean(row.get("currency")) or None
            adjustment = _clean(row.get("adjustment")) or (
                "adjusted_close" if adj_close is not None else "unknown"
            )
            # A date-only value IS the trading date; converting midnight UTC to
            # an exchange timezone could shift it to the previous (possibly
            # weekend) day. Full timestamps are converted properly.
            bar_date = stamp.date() if date_only else trading_date_for(stamp, tz)
            status, flags, issues = assess_bar(
                open_=open_,
                high=high,
                low=low,
                close=close,
                volume=volume,
                adj_close=adj_close,
                timestamp=stamp,
                trading_date=bar_date,
                previous_close=previous_close,
                jump_threshold=jump_threshold,
                is_synthetic=is_synthetic,
                date_only_timestamp=date_only,
                row_currency=row_currency,
                instrument_currency=instrument.currency,
                is_trading_session=calendar.is_session(bar_date),
            )
            row_data = {
                "open": open_, "high": high, "low": low, "close": close,
                "volume": volume, "adj_close": adj_close, "timestamp": stamp.isoformat(),
            }
            if status == "REJECTED":
                rejected_rows += 1
                for issue in issues:
                    if issue.severity == "REJECT":
                        record_price_issue(
                            db,
                            instrument_id=instrument.id,
                            source=source,
                            provider_timestamp=stamp,
                            issue=issue,
                            row_data=row_data,
                            notify=notify_quality_alerts,
                        )
                        errors.append(f"row {line_no}: {issue.reason}")
                continue
            for issue in issues:
                if issue.severity == "SUSPECT":
                    record_price_issue(
                        db,
                        instrument_id=instrument.id,
                        source=source,
                        provider_timestamp=stamp,
                        issue=issue,
                        row_data=row_data,
                        notify=notify_quality_alerts,
                    )
                    warnings.append(f"row {line_no}: {issue.reason}")
            if status == "SUSPECT":
                suspect_rows += 1
            if is_synthetic:
                synthetic_rows += 1
            pending.append(
                PriceBar(
                    instrument_id=instrument.id,
                    interval="1d",
                    timestamp=stamp,
                    open=open_,
                    high=high,
                    low=low,
                    close=close,
                    adj_close=adj_close,
                    volume=volume,
                    currency=instrument.currency,
                    source=source[:64],
                    is_synthetic=is_synthetic,
                    collected_at=collected_at,
                    trading_date=bar_date,
                    adjustment_method=adjustment[:32],
                    validation_status=status,
                    quality_flags=flags,
                    meta={"imported_from": "csv"},
                )
            )
            previous_close = close
            seen.add(key)
        except Exception as exc:
            errors.append(f"row {line_no}: {exc}")

    imported = 0
    if pending:
        db.add_all(pending)
        try:
            if commit:
                db.commit()
            else:
                db.flush()
            imported = len(pending)
        except IntegrityError as exc:
            db.rollback()
            errors.append(f"database rejected the batch: {str(exc.orig)[:160]}")
    elif commit:
        # Persist recorded rejected/suspect issues even when no bar is accepted.
        db.commit()

    if preview_tx is not None:
        # Discard previewed bars/issues even if the caller forgets to roll back.
        try:
            preview_tx.rollback()
        except Exception:
            db.rollback()

    if skipped:
        warnings.append(f"{skipped} row(s) skipped as duplicate timestamps")
    if synthetic_rows:
        warnings.append(
            f"{synthetic_rows} row(s) are marked synthetic and will be excluded from real model evaluation"
        )
    return ImportReport(
        kind="prices",
        preview=not commit,
        rows=rows,
        imported=imported,
        skipped=skipped,
        errors=errors[:50],
        warnings=warnings,
    )
