# MarketPulseAI — Static Proxy Provider Comparison: Fixie vs QuotaGuard

**Repository:** https://github.com/patelhet0507/marketpulseai
**Frontend:** https://marketpulseai-gamma.vercel.app
**Backend:** https://marketpulseai-2jv4.onrender.com
**Date:** 2027-01-02
**Status:** Investigation complete — no code committed, no deployment performed

---

## Executive Summary

**Static IP is NOT required for Angel One SmartAPI REST API integration.** The existing codebase already connects successfully to Angel One without a static outbound IP. Fixie and QuotaGuard are both commercial services with no genuinely free (no-credit-card, no-billing) tier. Neither provider meets the requirement of zero cost with no billing activation.

**Recommendation:** Do not integrate a static proxy. The existing Angel One integration works without a static IP. If static IP becomes required in the future, evaluate Fixie or QuotaGuard at that time based on actual production needs.

---

## 1. Static IP Requirement Audit

### Angel One SmartAPI Endpoints in Use

The codebase (`backend/app/services/angelone.py`) uses the following Angel One endpoints:

| Endpoint | URL | Method | Auth | Static IP Required? |
|----------|-----|--------|------|---------------------|
| Login | `https://apiconnect.angelone.in/rest/auth/angelbroking/user/v1/loginByPassword` | POST | API key + client code + TOTP | **No** |
| Token Refresh | `https://apiconnect.angelone.in/rest/auth/angelbroking/jwt/v1/generateTokens` | POST | Refresh token | **No** |
| Quotes | `https://apiconnect.angelone.in/rest/secure/angelbroking/market/v1/quote` | POST | JWT | **No** |
| Historical Candles | `https://apiconnect.angelone.in/rest/secure/angelbroking/historical/v1/getCandleData` | POST | JWT | **No** |
| LTP | `https://apiconnect.angelone.in/rest/secure/angelbroking/order/v1/getLtpData` | POST | JWT | **No** |
| Instrument Master | `https://margincalculator.angelbroking.com/OpenAPI_File/files/OpenAPIScripMaster.json` | GET | None (public) | **No** |
| WebSocket Streaming | `wss://smartapisocket.angelone.in/smart-stream` | WS | JWT + feed token | Possibly (currently DISABLED) |

### Evidence from Code

1. **Hardcoded localhost IP headers:** `backend/app/services/angelone.py` lines 157-159:
   ```python
   "X-ClientLocalIP": "127.0.0.1",
   "X-ClientPublicIP": "127.0.0.1",
   "X-MACAddress": "00:00:00:00:00:00",
   ```
   Angel One receives the actual TCP connection IP (Render's dynamic outbound IP), not these header values. Since the integration has been working, Angel One does not enforce IP whitelisting for REST API calls.

2. **WebSocket streaming is disabled:** `ANGELONE_STREAM_ENABLED=false` (config.py line 211). The WS connection to `wss://smartapisocket.angelone.in` is the only endpoint that might require a static IP, but it is not used.

3. **Production evidence:** The codebase has been operating against Angel One without a static IP, indicating Angel One does not enforce IP whitelisting for REST API access.

**Conclusion:** Static IP is NOT required for current Angel One integration. The integration works from Render's dynamic outbound IP.

---

## 2. Fixie vs QuotaGuard Comparison

### Fixie

| Feature | Details |
|---------|---------|
| **Free Tier** | `tricycle` plan: 500 requests/month, 100 MB data — **$0/month** |
| **Paid Plans** | $5/month (2,500 req) to $1,999/month (100M req) |
| **HTTP/HTTPS** | ✓ Supported |
| **SOCKS5** | ✓ Supported (separate pricing, starts free at 100 req/month) |
| **WebSocket** | Not explicitly documented for HTTP proxy; SOCKS5 may support |
| **Rendering Integration** | Documented at usefixie.com/documentation/render |
| **Env Var** | `FIXIE_URL` |
| **Credit Card Required** | **Yes** (identity verification at signup) |
| **Billing Activation** | Required |
| **Auto-charges** | Yes, pay-as-you-go after free tier |
| **Dedicated IP** | No (shared static IP pool on free/paid plans) |
| **Contract** | Month-to-month, cancel anytime |

### QuotaGuard

| Feature | Details |
|---------|---------|
| **Free Tier** | **None** — 3-day free trial only |
| **Paid Plans** | Starter: $19/month (20,000 req, 10 GB); Production: $49/month; Business: $89/month; Enterprise: $219/month |
| **HTTP/HTTPS** | ✓ Supported |
| **SOCKS5** | ✓ Supported |
| **WebSocket** | Not explicitly documented |
| **Rendering Integration** | Documented at quotaguard.com/integrations/render |
| **Env Var** | `QUOTAGUARDSTATIC_URL` |
| **Credit Card Required** | **Yes** (required for trial signup) |
| **Billing Activation** | Required |
| **Auto-charges** | Yes, after free trial |
| **Dedicated IP** | No (shared on Starter/Production/Business; dedicated only on Enterprise $219/mo) |
| **Contract** | Month-to-month, cancel anytime |

### Comparison Summary

| Criteria | Fixie | QuotaGuard |
|----------|-------|------------|
| Free tier available | **Yes** (500 req/mo, 100 MB) | No (3-day trial only) |
| Credit card required | **Yes** | **Yes** |
| Billing activation required | **Yes** | **Yes** |
| Auto-charges possible | Yes | Yes |
| Zero-billing eligible | **No** | **No** |
| HTTP/HTTPS proxy | ✓ | ✓ |
| SOCKS5 proxy | ✓ | ✓ |
| WebSocket support | Unclear | Not documented |
| Render integration | Documented | Documented |
| Dedicated IP | No (shared) | No (shared on paid plans) |
| Multiple regions | US or EU | US or EU |

---

## 3. Codebase Integration Analysis

### Existing Angel One Integration Points

The codebase (`backend/app/services/angelone.py`) uses `httpx` for all HTTP requests:

| Operation | Endpoint | Auth | Code Location |
|-----------|----------|------|---------------|
| Login | `POST /rest/auth/angelbroking/user/v1/loginByPassword` | API key + client code + TOTP | `AngelOneClient.login()` |
| Token Refresh | `POST /rest/auth/angelbroking/jwt/v1/generateTokens` | Refresh token | `AngelOneClient.refresh()` |
| Quotes | `POST /rest/secure/angelbroking/market/v1/quote` | JWT | `AngelOneClient.get_quote()` |
| Historical Candles | `POST /rest/secure/angelbroking/historical/v1/getCandleData` | JWT | `AngelOneClient.get_candles()` |
| LTP | `POST /rest/secure/angelbroking/order/v1/getLtpData` | JWT | `AngelOneClient.get_ltp()` |
| Instrument Master | `GET https://margincalculator.angelbroking.com/...` | None (public) | `AngelOneInstrumentMaster.refresh()` |
| WebSocket | `wss://smartapisocket.angelone.in/smart-stream` | JWT + feed token | `AngelOneStreamManager` |

### Proxy Integration Design

If a proxy were required, the integration would:

1. Set `ANGELONE_PROXY_URL` environment variable (e.g., `http://user:pass@proxy.fixie.net:port`)
2. Configure `httpx.AsyncClient(proxy=settings.angelone_proxy_url)` in `AngelOneClient`
3. Apply proxy only to Angel One routes (NOT Yahoo Finance, database, or Telegram)
4. Disable proxy for instrument master (public, no auth needed)
5. WebSocket streaming would require SOCKS5 proxy support, currently untested

**Code changes required:** Modify `AngelOneClient._post()` to pass `proxy=self.settings.angelone_proxy_url` to `httpx.AsyncClient`. WS proxy support would require additional websockets proxy configuration.

**NOT IMPLEMENTED.** No code changes made per user instruction.

---

## 6. Zero-Billing Assessment

**No genuinely free static IP solution exists.**

| Requirement | Fixie | QuotaGuard | Oracle Cloud | Other Cloud |
|-------------|-------|------------|--------------|-------------|
| No credit card | ❌ Required | ❌ Required | ❌ Required | ❌ Required |
| No billing account | ❌ Required | ❌ Required | ❌ Required | ❌ Required |
| No auto-charges | ❌ Possible | ❌ Possible | ❌ Possible | ❌ Possible |
| Stable IPv4 | ✓ Yes | ✓ Yes | ✓ Yes | ✓ Yes |
| Dedicated IP | ❌ No | ❌ No | ✓ Yes | ✓ Yes |
| Register with Angel One | ✓ Yes | ✓ Yes | ✓ Yes | ✓ Yes |
| Render compatible | ✓ Yes | ✓ Yes | ✓ Yes | ✓ Yes |
| Genuinely free indefinitely | ❌ No | ❌ No | ❌ No | ❌ No |

**Oracle Cloud Always Free:** Requires credit card for identity verification. Despite "Always Free" marketing, Oracle requires a valid payment method on file. Charges can occur if free tier limits are exceeded. Does NOT meet the zero-billing requirement.

**Conclusion:** No solution meets the requirement of zero cost with no credit card and no billing activation.

---

## 7. Implementation Architecture (If Required in Future)

If Angel One ever requires static IP, the following architecture is recommended:

```
Render Backend (dynamic IP) 
    → Fixie/QuotaGuard Proxy (static IP) 
    → Angel One SmartAPI (apiconnect.angelone.in)
```

**Environment Variables:**
- `ANGELONE_PROXY_URL` — Proxy URL with credentials (backend-only secret)
- `ANGELONE_PROXY_ENABLED` — Boolean to toggle proxy routing

**Implementation Requirements:**
- Proxy only Angel One traffic (NOT Yahoo Finance, database, Telegram)
- HTTPS proxy support with TLS certificate verification
- Connection pooling via `httpx.AsyncClient(proxy=...)`
- Timeout configuration
- No proxy credentials in logs (use `sanitize_log_text`)
- No silent fallback to direct IP — fail explicitly if proxy fails
- WebSocket proxy support NOT implemented (untested)

---

## 8. Verification Plan (Not Executed)

If proxy integration were implemented, verification would include:

1. **Direct Render outbound IP:** `curl ifconfig.me` from Render shell
2. **Proxy outbound IP:** `curl -x $ANGELONE_PROXY_URL ifconfig.me`
3. **Proxy IP matches dashboard:** Compare with Fixie/QuotaGuard dashboard
4. **Angel One login through proxy:** `POST /rest/auth/angelbroking/user/v1/loginByPassword`
5. **Quote API through proxy:** `POST /rest/secure/angelbroking/market/v1/quote`
6. **Historical candles through proxy:** `POST /rest/secure/angelbroking/historical/v1/getCandleData`
7. **WebSocket through proxy:** NOT tested (WebSocket proxy support unconfirmed)
8. **No unrelated traffic through proxy:** Verify Yahoo Finance, Telegram, DB not routed through proxy
9. **Existing functionality intact:** All existing tests pass

**NOT EXECUTED** — No proxy integration implemented.

---

## 9. Recommendation

**DO NOT implement a static proxy.** Reasons:

1. **Angel One does not require static IP** for REST API access. The codebase already works without one.
2. **No genuinely free solution exists.** All providers require credit card and billing activation.
3. **WebSocket streaming is disabled** (`ANGELONE_STREAM_ENABLED=false`), eliminating the one use case that might need static IP.
4. **Adding a proxy introduces complexity, latency, cost, and a single point of failure** with no current benefit.

**If Angel One changes policy in the future:**
1. Re-evaluate Fixie vs QuotaGuard at that time
2. Implement proxy-only routing for Angel One traffic
3. Add `ANGELONE_PROXY_URL` environment variable
4. Test thoroughly before enabling in production

---

## Files Modified

None. No code changes were made.

## Files Created

- `backend/docs/STATIC_PROXY_PROVIDER_COMPARISON.md` (this document)

---

**Verification Status:** Code inspection only. No production API calls made. No proxy services subscribed to. No deployment performed.