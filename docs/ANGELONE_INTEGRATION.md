# Angel One SmartAPI Integration (MarketPulseAI)

## What this integration does
- Primary Indian market data provider (NSE/BSE) for MarketPulseAI.
- Historical OHLCV candles via SmartAPI `getCandleData` (REST).
- Quote snapshots via SmartAPI market quote/LTP endpoints (REST).
- WebSocket V2 market stream support (binary tick parsing, reconnect/backoff, subscription tracking) for live ticks when enabled.
- Provider health/auth status surfaced via backend API.
- No trading/order placement/execution endpoints are used.

## Architecture
- `backend/app/services/angelone.py`
  - `AngelOneClient`: login (`loginByPassword` + TOTP), JWT/feed-token session, refresh (`generateTokens`), candle/quote calls.
  - `AngelOneInstrumentMaster`: downloads official OpenAPI scrip master JSON, resolves NSE/BSE symbol -> instrument token.
  - `AngelOneStreamManager`: WS v2 connection (`wss://smartapisocket.angelone.in/smart-stream`), subscribe/resubscribe, binary packet parsing (LTP/QUOTE/SNAP_QUOTE), latest-tick cache, reconnect with exponential backoff+jitter.
- `backend/app/connectors/prices.py`
  - `AngelOnePriceProvider` registered as `angelone` (historical candles through common `PriceProvider` interface).
- `backend/app/services/market_data.py`
  - Stores candles in `price_bars` with provider=`angelone`, source timestamps, validation/quality flags, duplicate prevention.
- `backend/app/api/routes/angelone.py`
  - Status/auth check, instrument master refresh, symbol resolve/map, quote snapshot, stream status.
- `backend/app/api/routes/markets.py`
  - Indian (NSE/BSE) fetch defaults to Angel One when configured; Yahoo fallback only when explicitly available/enabled and Angel One is not explicitly requested.

## Security
- Credentials (`ANGELONE_*`) are backend env vars only; never exposed to frontend.
- JWT/feed tokens are kept in-process only; never logged/returned.
- Logs redact secrets/tokens.
- No trading APIs are implemented.

## Environment variables
```env
ANGELONE_ENABLED=true
ANGELONE_API_KEY=
ANGELONE_CLIENT_CODE=
ANGELONE_PIN=
ANGELONE_TOTP_SECRET=
ANGELONE_HISTORICAL_ENABLED=true
ANGELONE_STREAM_ENABLED=false
ANGELONE_PREFERRED_EXCHANGE=NSE
ANGELONE_DEFAULT_MODE=QUOTE
ANGELONE_TOKEN_REFRESH_MARGIN_SECONDS=300
ANGELONE_RATE_LIMIT_PER_SECOND=1.0
ANGELONE_WS_HEARTBEAT_SECONDS=10
ANGELONE_WS_RECONNECT_MAX_SECONDS=120
```

## Local setup
1. Register/obtain SmartAPI credentials (see manual setup section below).
2. Put vars in backend `.env` (or Render env). Do not commit secrets.
3. Start backend (`uvicorn app.main:app ...`).
4. Verify auth: `POST /api/angelone/auth/check` (authenticated API user).
5. Refresh instrument master: `POST /api/angelone/instrument-master/refresh`.
6. Map an instrument: `POST /api/angelone/map/{instrument_id}`.
7. Fetch candles: `POST /api/instruments/{instrument_id}/prices/fetch?provider=angelone`.
8. Quote snapshot: `GET /api/angelone/quote/{instrument_id}`.
9. Status: `GET /api/angelone/status`.

## Data quality / fallback rules
- Angel One is preferred for NSE/BSE when configured.
- Yahoo is fallback only when enabled and Angel One was not explicitly selected.
- Bars store `source=angelone`, timestamps, validation status, quality flags.
- Duplicate candles are skipped by (instrument, interval, timestamp).
- Invalid OHLC rows are rejected and recorded as price data issues (existing market quality system).
- No stale quote is marked live; stream status exposes `last_message_at`/connected/error.

## Limitations / honest notes
- Real-time streaming requires valid SmartAPI credentials, market hours, and a running process with `ANGELONE_STREAM_ENABLED=true`; it was not live-verified in this environment (no credentials).
- SmartAPI historical interval availability/ranges are enforced by Angel One; the adapter chunks requests and returns errors clearly.
- Instrument mapping depends on Angel One scrip master; refresh before mapping if symbols change.
- This integration does not place orders or modify trading state.
