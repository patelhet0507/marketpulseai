# Market Data Providers

All provider status is visible in API/UI (`/api/markets/coverage`, provider config). No provider is used silently across accounts.

## Angel One SmartAPI (Indian, primary when configured)
- Env: `ANGELONE_API_KEY`, `ANGELONE_CLIENT_CODE`, `ANGELONE_PIN`, `ANGELONE_TOTP_SECRET`, `ANGELONE_ENABLED`.
- Data: NSE/BSE historical candles + quote snapshots; WS v2 stream support (manager implemented).
- Real-time: possible via SmartAPI WS/quote (market hours, credentials, single-worker). Not live-verified here.
- Limits: SmartAPI rate limits/terms apply; use conservative rate.
- Setup: see `docs/ANGELONE_INTEGRATION.md`.

## Yahoo Finance (unofficial/delayed)
- Env: `ENABLE_YAHOO_PRICES=true` to opt in.
- Data: historical/delayed chart bars for mapped symbols.
- Limitations: unofficial, delayed, may be rate-limited/blocked. Never treated as real-time.

## NSE/BSE restricted placeholder
- `india_exchange_prices` exists but requires authorized/licensed endpoint; not a free live source.

## Finnhub
- Env: `FINNHUB_API_KEY`.
- Used for supported connector flows when configured. Free tier limited.

## Alpha Vantage
- Env: `ALPHA_VANTAGE_API_KEY`.
- Free tier strict rate limits.

## FRED
- Env: `FRED_API_KEY`, `ENABLE_FRED=true`.

## SEC EDGAR
- Env: `SEC_USER_AGENT` with real contact email (required by SEC).

## GDELT / RSS
- `ENABLE_GDELT`, `ENABLE_RSS` toggles.

## X / Reddit
- `X_BEARER_TOKEN`, `REDDIT_CLIENT_ID/SECRET` (only if configured; availability/terms vary).

## Provider credential isolation
- Platform env creds are platform-level. Personal provider creds are per-account encrypted records (`/api/credentials`) and never cross accounts. Resolution is account-scoped.
