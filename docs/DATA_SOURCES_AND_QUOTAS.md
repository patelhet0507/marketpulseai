# Data sources, coverage and quotas

This document is deliberately conservative. A source is listed as **working**
only if its adapter exists *and* it was reachable during development. Everything
else is marked restricted, unconfigured or unavailable. Provider quotas change
frequently - always re-check the provider's own documentation.

Verification was performed during development (December 2026) from a single
machine; network conditions and shared-IP rate limits vary.

## Provider reliability semantics

Every collection run records: HTTP status, outcome
(`SUCCESS|NO_NEW_DATA|EMPTY|FAILED|RATE_LIMITED|TIMEOUT|MALFORMED|NOT_CONFIGURED|UNAVAILABLE|DISABLED`),
records received/accepted/rejected, duplicates, rate-limit flag, duration and
data freshness. A provider is only `healthy` after a recent run that actually
ingested records.

- **HTTP 200 with zero usable records is `EMPTY`, not success.** It does not
  update `last_success_at`.
- **HTTP 429** sets `rate_limited`, applies exponential backoff (base 60 s, cap
  1 h, or the provider's `Retry-After` when longer) and blocks the next poll.
- **Timeouts / malformed payloads** are distinct outcomes with backoff.
- **Missing credentials** are `NOT_CONFIGURED`: recorded, no retry storm.
- Polling never runs more often than the source's polling interval.

Availability is reported separately from runtime status:
`AVAILABLE`, `NOT_CONFIGURED`, `RESTRICTED`, `UNAVAILABLE` (plus the enabled
toggle in the UI).

## SEC EDGAR setup

No SEC account is needed, but SEC requires a descriptive `User-Agent` with a
real contact email:

```env
SEC_USER_AGENT=MarketPulseAI you@your-domain.com
```

- Placeholder domains (`example.com`, etc.) are rejected by validation.
- If missing/invalid, SEC ingestion is reported as `NOT_CONFIGURED` - never
  as success - and the connector refuses before making any request.
- The contact is configuration, not a secret; tokens/keys are never logged.
- SEC fair-access policy applies (be polite, ~10 requests/second max).

## Ground rules

- Only official RSS/Atom feeds, authorized public APIs and permitted metadata
  are used. No paywall, login or anti-bot bypass.
- Only headline, link, timestamps, permitted summary and provider metadata are
  stored - never full copyrighted article text.
- External content is untrusted data. Instructions inside articles are never
  followed.
- Delayed data is never represented as real-time.
- Reliability grades: **A** official exchange/regulator/company, **B**
  established financial news, **C** verified social accounts, **D** unverified
  public discussion.

## Global news

| Source | Adapter | Access | Status | Capability | Quotas / notes |
|---|---|---|---|---|---|
| GDELT DOC 2.0 | `gdelt` | keyless, free | Enabled | Delayed global news metadata | Free; be polite. A `429 Too Many Requests` was observed from this environment; the connector records the failure and backs off instead of retrying aggressively. |
| Economic Times Markets | `rss` | public RSS | Enabled | Delayed headlines/summaries | Feed reachable (HTTP 200, 50 entries observed). |
| Moneycontrol | `rss` | public RSS | Enabled | Delayed | Reachable (200, 15 entries). |
| Business Standard | `rss` | public RSS | Enabled | Delayed | Reachable (200, 35 entries). |
| Mint | `rss` | public RSS | Enabled | Delayed | Reachable (200, 35 entries). |
| CNBC | `rss` | public RSS | Enabled | Delayed | Reachable (200, 30 entries). |
| MarketWatch | `rss` | public RSS | Enabled | Delayed | Reachable (200, 10 entries). |
| Yahoo Finance News | `rss` | public RSS | **Disabled** | Delayed | Feed endpoint returned HTTP 404 during verification. Configure a working permitted URL before enabling. |
| Reuters | `unavailable` | licensed API only | Disabled | None | No open public feed. A licensed API must be supplied. |
| Bloomberg | `unavailable` | licensed API only | Disabled | None | No open public feed. |
| Financial Times | `unavailable` | paywalled | Disabled | None | No permitted public machine feed configured. |
| Finnhub | `finnhub` | free API key | Disabled until key | Delayed, rate-limited | Free tier changes over time; check finnhub.io pricing. |
| Alpha Vantage | `alpha_vantage` | free API key | Disabled until key | Delayed + vendor sentiment | Free tier is heavily limited (historically 25 req/day); verify current terms. Vendor sentiment is not a calibrated probability. |

RSS feeds are controlled by publishers and can change or disappear without
notice. The connector health page exposes failures instead of hiding them.

## Exchanges and company disclosures

| Exchange / source | Adapter | Status | Capability | Notes |
|---|---|---|---|---|
| SEC EDGAR (NYSE/NASDAQ issuers) | `sec_edgar` | Enabled (requires real User-Agent) | Announcements only, delayed | Official filings Atom feed. SEC fair-access policy: descriptive UA with contact, max ~10 req/s. |
| NSE | `nse` | Disabled | Announcements only, restricted, delayed | Official APIs use sessions and anti-bot protections. Supply an authorized endpoint; the app never bypasses protections. |
| BSE | `bse` | Disabled | Announcements only, restricted, delayed | Same constraint. |
| NYSE / NASDAQ | via SEC EDGAR | Partial | Disclosures only | No exchange price feed without a licence. |
| LSE, Deutsche Börse/XETRA, Euronext, TSE, HKEX, SSE, SZSE, TSX, ASX | `exchange_disclosure` | Architecture only (disabled) | Varies; all restricted | Each needs an authorized endpoint/licence. Capability registry records `restricted`/`unavailable` honestly. |

No exchange integration provides real-time prices. NSE/BSE price data requires an
authorized data licence; the adapter refuses rather than scraping.

## Government and regulatory

| Source | Adapter | Status | Verified | Notes |
|---|---|---|---|---|
| US SEC press releases | `rss` | Enabled | HTTP 200 | Official RSS |
| Federal Reserve press releases | `rss` | Enabled | HTTP 200 | Official RSS |
| FDA press releases | `rss` | Enabled | HTTP 200 | Official RSS |
| European Central Bank press | `rss` | Enabled | HTTP 200 | Official RSS |
| RBI | `unavailable` | Disabled | — | No stable public machine feed configured; add an approved endpoint. |
| SEBI | `unavailable` | Disabled | — | Same. |
| US Treasury | `unavailable` | Disabled | — | Configure an approved Treasury endpoint. |
| Indian Ministry of Finance | `unavailable` | Disabled | — | Registered with an explicit reason; add an approved endpoint. |
| European Commission | `unavailable` | Disabled | — | Registered with an explicit reason; add an approved endpoint. |
| UK FCA | `unavailable` | Disabled | — | Registered with an explicit reason; add an approved endpoint. |

## Macroeconomic

| Source | Adapter | Status | Notes |
|---|---|---|---|
| FRED (CPI, rates, GDP, unemployment...) | `fred` | Disabled until `FRED_API_KEY` | Free key; series observations only. |
| FX reference rates | `frankfurter` | Enabled | Free, keyless, ECB daily reference rates - **not real-time FX**. |
| Central bank announcements | regulator RSS | Partial | Only where an official feed exists. |
| Bond yields, PMI, employment | FRED series when configured | Partial | Not all series are seeded. |

## Industry intelligence

| Source | Adapter | Status | Notes |
|---|---|---|---|
| ClinicalTrials.gov v2 | `clinicaltrials` | Enabled | Free keyless registry API; updates lag registrations. |
| FDA announcements | `rss` | Enabled | Official press feed. |
| Patents | none | Not integrated | Needs an official patent API (e.g. USPTO) before claiming coverage. |
| Government tenders / defence contracts | none | Not integrated | Requires an official portal or paid feed. |
| Semiconductor / energy / shipping / commodities | partial | RSS or price provider must be configured | No silent coverage claim. |

## Social

| Source | Adapter | Status | Notes |
|---|---|---|---|
| X API | `x_api` | Disabled until bearer token | Paid/limited access. Content is untrusted (grade C/D). |
| Reddit | `reddit` | Disabled until OAuth credentials | Free tier limits. Untrusted discussion (grade D). |
| Curated RSS alternative | `rss` | Available | For public company/journalist feeds where permitted. |

## Prices

| Provider | Adapter | Status | Notes |
|---|---|---|---|
| Yahoo chart endpoint | `yahoo` | Disabled by default (`ENABLE_YAHOO_PRICES`) | Unofficial public endpoint, **delayed** (never real-time), unpublished quota. Symbol mapping required per instrument (`provider_symbols.yahoo` or legacy metadata). Declared for NASDAQ/NYSE/NSE/BSE equities, indices, ETFs, ADRs/GDRs only. You must review and comply with the provider's current terms; no credentials or cost are involved, but access may be throttled or blocked at any time. |
| CSV import | `POST /instruments/{id}/prices/import` (+ `/preview`) | Available | Fully free: broker/exchange exports. See [`CSV_IMPORT.md`](CSV_IMPORT.md). Synthetic flags are preserved. This is the only configured path for exchanges without an adapter below. |
| NSE/BSE official prices | `india_exchange_prices` | `REQUIRES_AUTHORIZATION` | Placeholder adapter that always reports unavailable. Real use requires an **authorized exchange data licence or a licensed vendor endpoint** - cost, quota and credentials are whatever that licence specifies and must be documented by the operator before enabling. The project adds no paid service and does not bypass exchange protections. |
| Other registered exchanges (LSE, XETRA, EPA, TSE, HKEX, SSE, SZSE, TSX, ASX, ...) | none | Architecture only | Registry entries with capability notes but no price adapter. Coverage comes only from CSV imports or a future licensed adapter; the Markets page shows their stored counts (usually zero) rather than claiming coverage. |
| Demo synthetic prices | seed script | Demo only | `is_synthetic=True`, amber UI marker, refused by real evaluation. |

Every fetch attempt outcome (success / empty / failed, duration, records
received/stored, sanitized error and the provider's declared capabilities) is
persisted in `price_provider_runs` and surfaced read-only on
`GET /api/markets/coverage` - that endpoint never probes a provider live, so a
provider with no recorded attempt shows as disabled/unprobed, not healthy.

## AI models and licences

| Model | Role | Weights licence |
|---|---|---|
| Baseline heuristic | Transparent reference | n/a (no weights) |
| FinBERT (`ProsusAI/finbert`) | Sentiment | **UNVERIFIED - check the model card** |
| DeBERTa-v3 fine-tuned | Event classification | **UNVERIFIED - check the model card and your training data licence** |
| Qwen2.5-1.5B-Instruct | Structured extraction | **UNVERIFIED - check the Qwen model card** |
| XGBoost artifacts | Market-impact features | Trained locally; dataset licence is your responsibility |

Software licences (open source libraries) are separate from model-weight
licences. The registry stores both `weights_license` and
`training_dataset_license`; unknown values are literally recorded as
`UNVERIFIED` rather than guessed.

## Reliability and evidence quality

Source reliability affects *evidence quality*, not automatically the direction
of a stock. A grade-D rumour can produce a prediction, but the evidence score,
notification caps and UI labels make its weakness explicit.
