# CSV import (fully free data path)

Any instrument list or OHLCV export can be imported without a paid API. Use the
dashboard (Stock Explorer → Import instruments; Stock page → Import CSV; Global
Markets → Exchange calendar import) or the API directly. All endpoints require
the dashboard API key when one is set.

Every import has a **preview** twin that validates the exact same rows but
writes nothing (no instruments, bars, calendar rows or data-quality issues) and
returns `"preview": true`:

| Commit endpoint | Preview endpoint |
|---|---|
| `POST /api/instruments/import` | `POST /api/instruments/import/preview` |
| `POST /api/instruments/{id}/prices/import` | `POST /api/instruments/{id}/prices/import/preview` |
| `POST /api/markets/calendars/import` | `POST /api/markets/calendars/import/preview` |

## Instrument import

`POST /api/instruments/import`

The full column reference, validation rules, conflict semantics and lifecycle
model are in [`INSTRUMENT_MASTER.md`](INSTRUMENT_MASTER.md).

```json
{
  "exchange_code": "NSE",
  "update_existing": false,
  "csv": "ticker,name,exchange,asset_type,status,provider_symbols\nMYCO,My Company Ltd,NSE,equity,active,yahoo:MYCO.NS|nse:MYCO\n"
}
```

Highlights:

- validates ticker, exchange, country, currency, asset type, status, ISIN;
- detects duplicates, ISIN conflicts and conflicting name mappings;
- preserves existing IDs/relationships; `update_existing=true` updates
  metadata only;
- separates indexes/benchmarks from operating companies;
- records provider symbols separately from canonical identity;
- returns `imported`, `updated`, `skipped`, `conflicts`, `errors`,
  `warnings`, `by_asset_type` and `by_status`.

## Price import

`POST /api/instruments/{instrument_id}/prices/import`

```json
{
  "csv": "timestamp,open,high,low,close,volume,adj_close,source,adjustment,currency,is_synthetic\n2024-06-03T12:00:00Z,190,195,189,194,1000000,193.5,broker-export,adjusted,USD,0\n"
}
```

| Column | Required | Notes |
|---|---|---|
| `timestamp` or `date` | yes | ISO-8601 UTC recommended, or `YYYY-MM-DD` (the trading date itself) |
| `open`, `high`, `low`, `close` | yes | positive and consistent (`low <= open/close <= high`) |
| `volume` | no | non-negative |
| `adj_close` | no | missing values are flagged `MISSING_ADJUSTED_CLOSE` |
| `ticker` | no | must match the target instrument |
| `currency` | no | must match the instrument currency, otherwise rejected |
| `source` | no | provider name stored on each bar (default `csv-import`) |
| `adjustment` | no | `raw`, `adjusted`, `split_adjusted`, ... (default `unknown`) |
| `is_synthetic` | no | `1/true` flags demo bars; excluded from real evaluation |

Validation (see `services/market_quality.py`):

- **Rejected** rows (non-positive prices, invalid OHLC, negative volume, future
  timestamps, currency mismatch) are **not inserted** into `price_bars`.
  They are preserved in `price_data_issues` with the original values and a
  reason, and summarised in the import report.
- **Suspicious** rows (single-bar move > `PRICE_JUMP_SUSPECT_THRESHOLD`, weekend
  timestamps, or a date marked non-trading/holiday in the stored exchange
  calendar) are stored with `validation_status=SUSPECT`, quality flags and an
  issue record. The calendar flag is `NON_TRADING_SESSION`.
- Duplicate timestamps are skipped.
- Each bar records `collected_at`, `trading_date` (exchange timezone),
  `adjustment_method`, `validation_status` and `quality_flags`.

Limits: 5,000 instrument rows / 100,000 price rows / 50,000 calendar rows per
request.

## Exchange calendar import

`POST /api/markets/calendars/import` (and `/preview`) stores explicit exchange
sessions. Nothing is generated: dates without a row fall back to Mon-Fri and are
reported everywhere as `weekday_fallback`, **not** as verified holidays.

```json
{
  "update_existing": false,
  "csv": "exchange,date,is_trading_day,open_time,close_time,is_early_close,holiday_name,calendar_source\nNSE,2024-06-03,true,09:15,15:30,false,,official_nse_calendar\nNSE,2024-06-04,false,,,,Test Holiday,official_nse_calendar\nNSE,2024-06-05,true,09:15,14:00,true,,official_nse_calendar\n"
}
```

| Column | Required | Rules |
|---|---|---|
| `exchange` | yes | must exist in the exchange registry |
| `date` | yes | `YYYY-MM-DD`, exchange-local trading date |
| `is_trading_day` | yes | `true/false` or `1/0` |
| `open_time`, `close_time` | trading rows only | exchange-local `HH:MM[:SS]`; both required, close after open. Holiday rows must leave them empty |
| `is_early_close` | no | default `false`; trading rows only |
| `holiday_name`, `note` | no | free text |
| `calendar_source` | no | provenance label (default `operator_import`). Values starting with `official` are treated as official **only** when every row for the range is explicit; the label itself is operator-supplied and the import warns it is not independently verified |

Duplicate `(exchange, date)` rows in one file are skipped; an existing row with
different values is a conflict unless `update_existing=true`.

Read endpoints:

- `GET /api/markets/calendars/{exchange_code}?from_date=&to_date=` - stored rows.
- `GET /api/markets/calendars/{exchange_code}/session?date=YYYY-MM-DD` - one
  session with local/UTC bounds, `is_explicit`, `calendar_source` and
  `calendar_fully_verified`. Weekday-fallback answers carry
  `calendar_source=weekday_fallback` and no invented market hours.

## Price fetching alternative

`POST /api/instruments/{instrument_id}/prices/fetch?days=365` or:

```bash
python -m app.cli fetch-prices --ticker AAPL --ticker ^NSEI --enable-yahoo
```

uses the optional Yahoo chart endpoint (`ENABLE_YAHOO_PRICES=true`). It is
**unofficial and delayed**, may be rate-limited, and is never described as
real-time exchange data. When disabled the API returns a 503 explaining how to
enable it; CSV import remains the fully-free fallback.

## Quality review

- `GET /api/data-quality/summary` - freshness, staleness, missing business days,
  suspect/synthetic bars, provider mix.
- `GET /api/data-quality/issues?resolved=false` - auditable rejected rows.
- `POST /api/data-quality/issues/{id}/resolve` - mark resolved with a note
  (the original row data is retained).
- `GET /api/instruments/{id}/data-quality` - per-instrument summary.

## Import report

```json
{
  "kind": "prices",
  "preview": false,
  "rows": 4,
  "imported": 2,
  "updated": 0,
  "skipped": 1,
  "conflicts": 0,
  "errors": ["row 5: inconsistent OHLC range (need low <= open/close <= high)"],
  "warnings": ["row 2: close moved 42.0% versus the previous bar; verify corporate action"],
  "by_asset_type": {},
  "by_status": {}
}
```
