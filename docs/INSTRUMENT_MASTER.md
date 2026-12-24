# Instrument master

The instrument master defines which companies, indexes and other assets the
system can recognise in news and price data. It is deliberately explicit: no
instrument is invented, and provider symbols never replace canonical identity.

## Identity model

```
Instrument (canonical)                  InstrumentListing (cross-listings)
  exchange_id + ticker  (unique)  <----  exchange_id + ticker
  isin (optional, unique)
  country, currency (ISO codes; default from the exchange registry)
  timezone: inherited from Exchange.timezone, exposed read-only in the API -
            stored once on the exchange, never duplicated per instrument
  asset_type  (equity|index|etf|adr|gdr|bond|fund|commodity|fx|other)
  status      (active|inactive|delisted|unverified)
  provider_symbols {"yahoo": "RELIANCE.NS", "nse": "RELIANCE"}   (JSON)
  parent_instrument_id  -> another Instrument (e.g. subsidiary)
  aliases     ["Reliance", "RIL"]      (used for news matching)
```

- `(exchange, ticker)` is the canonical key. Two listings of one company are
  separate rows/listing records - never silently merged.
- `provider_symbols` is provider-specific (`yahoo`, `nse`, `bse`, ...). A Yahoo
  suffix (`RELIANCE.NS`) is not the instrument's identity.
- `parent_instrument_id` records corporate structure. Parent and subsidiary are
  distinct instruments; event mapping never substitutes one for the other.
- Benchmarks are `asset_type=index` (or `etf` for index trackers) and carry
  `metadata.is_benchmark=true` / `metadata.is_index=true`. They are excluded
  from company-level prediction unless the event is macro/market-wide.

## CSV columns

`POST /api/instruments/import` with:

```json
{ "exchange_code": "NSE", "update_existing": false, "csv": "ticker,name,...\n..." }
```

| Column | Required | Rules |
|---|---|---|
| `ticker` | yes | `A-Z 0-9 . ^ _ -`, 1-32 chars, uppercased |
| `name` | yes | company name, max 255 chars |
| `exchange` | yes unless `exchange_code` is given | must exist in the exchange registry |
| `isin` | no | 12 chars, format `XX...........` (validated), unique |
| `asset_type` | no | one of the allowed types (default `equity`) |
| `status` | no | `active`, `inactive`, `delisted`, `unverified` (default `active`) |
| `country` | no | ISO 3166-1 alpha-2 (default: exchange country) |
| `currency` | no | ISO 4217 (default: exchange currency) |
| `sector`, `industry` | no | free text, 128 chars |
| `aliases` | no | separated by `|` or `;`, max 20 |
| `provider_symbols` | no | `provider:symbol` pairs, e.g. `yahoo:RELIANCE.NS|nse:RELIANCE` |
| `yahoo_symbol` | no | convenience for `provider_symbols.yahoo` |
| `listings` | no | cross-listings `EXCHANGE:TICKER` separated by `|`, e.g. `BSE:500325` |
| `parent_ticker`, `parent_exchange` | no | link to an existing instrument; missing parent is a warning, not a guess |
| `is_benchmark` | no | `true/1` sets `metadata.is_benchmark` |

A header-only template is at [`templates/instruments_template.csv`](templates/instruments_template.csv).

Example (**format illustration only** - `EXAMPLECO` is not an instrument and
must not be treated as market coverage):

```csv
ticker,name,exchange,asset_type,status,country,currency,provider_symbols,listings,parent_ticker,parent_exchange,is_benchmark
EXAMPLECO,Example Company Ltd,NSE,equity,active,IN,INR,yahoo:EXAMPLECO.NS|nse:EXAMPLECO,BSE:500000,EXAMPLEPARENT,NSE,false
```

## Duplicate and conflict rules

| Situation | Behaviour |
|---|---|
| Same `(exchange, ticker)` already exists, metadata compatible | `skipped` |
| Same key but different name/ISIN | `conflicts += 1` and an error explaining `update_existing=true` |
| ISIN already belongs to another instrument | conflict, row rejected |
| Listing `EXCHANGE:TICKER` already exists | warning, listing skipped |
| `update_existing=true` | updates metadata only (name, sector, industry, country, currency, status, aliases, provider symbols, benchmark flags). **ID, ticker, exchange and ISIN relationships are preserved.** |
| Parent not found | warning; `parent_instrument_id` stays empty (never invented) |

## Import summary

```json
{
  "kind": "instruments",
  "rows": 10,
  "imported": 4,
  "updated": 2,
  "skipped": 3,
  "conflicts": 1,
  "errors": ["row 6: conflicting mapping ... Pass update_existing=true to reconcile."],
  "warnings": ["1 listing already exists; skipped"],
  "by_asset_type": {"equity": 5, "index": 1},
  "by_status": {"active": 5, "unverified": 1}
}
```

## Exchange registry and realistic coverage

The seed registry contains NSE, BSE, NASDAQ, NYSE, LSE, XETRA, EPA, TSE, HKEX,
SSE, SZSE, TSX and ASX with country, currency, IANA timezone and capability
notes. A registry entry is **architecture only** until instruments and prices
are actually imported: `GET /api/markets/coverage` reports the stored counts
per exchange (active instruments, real instruments with prices, missing real
data, stale real data, demo instruments, latest real/demo bar, provider mix)
so an exchange with zero imported instruments honestly shows zero coverage.

Trading calendars live in `market_calendars` (see `CSV_IMPORT.md`). When no
explicit rows exist for an exchange, session logic falls back to Mon-Fri and
data-quality reports label it `calendar_basis=weekday_fallback` with
`calendar_fully_verified=false` - missing-day counts then cannot know about
holidays. With complete official-source rows they report
`official_calendar` / verified, and holiday bars import as SUSPECT
(`NON_TRADING_SESSION`).

Asset classes beyond equities/indices/ETFs (`fx`, `commodity`, `bond`, ...) can
be stored in the master, but only where price rows are imported - no provider
in this project currently supplies fx, commodity or crypto prices, and
`crypto` is not an accepted import asset type until a reliable, permitted
source exists. Nothing here claims real-time data: the only live-capable
adapter is the opt-in, unofficial, delayed Yahoo endpoint.

## What is deliberately not done

- No exchange symbol master is downloaded (no external requests in this
  environment).
- No instrument is created from a guessed name.
- Whole-market coverage is **not** claimed: the starter universe is small and
  expanding it is an explicit import.

## Verification

`backend/tests/test_instrument_master.py` covers validation, duplicates,
conflicts, reconciliation, ISIN uniqueness, listings, parent links and
benchmark separation. `backend/tests/test_global_market_coverage.py` covers
exchange-scoped tickers, asset classes, calendar import/preview, timezone
conversion, holiday-aware data-quality reporting, provider-run persistence and
the coverage endpoint.
