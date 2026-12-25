# Telegram bot — complete setup guide

MarketPulse can deliver market alerts, financial news, AI research
(prediction) notifications, provider-health alerts and daily briefings
to your personal Telegram chat, and answer commands there.
This guide explains **every manual step**, in order. Nothing needs the
bot token in chat, in source code, or in Git — it goes only in the
backend environment. Do not paste real tokens, passwords, or API keys
into documentation, screenshots, or chat messages.

**Before you start:** the Telegram feature (including migration
`e7b3c9a45d18`) must be the code actually deployed/running. If it is not
deployed yet, follow `DEPLOYMENT.md` first; setup below assumes the
backend you configure is the one serving the dashboard.

---

## A. Telegram account setup (in the Telegram app)

1. Open **Telegram** on your phone/desktop and make sure you are logged in.
2. Tap the search icon, type **BotFather**, and open the official
   BotFather account (blue verified check). Ignore look-alikes.
3. Send `/start`, then send `/newbot` and follow its prompts:
   - **Display name:** something friendly, e.g. `MarketPulse AI`.
     This is only a label; it does not need to be unique.
   - **Username:** must be unique worldwide and end in `bot`,
     e.g. `marketpulse_ai_bot`. This is how you (and only you, by
     searching) find the bot later.
4. BotFather replies with your **bot token** (looks like
   `123456789:AAExxx...`). This is a password for your bot:
   - Copy it into a password manager — never into Git, docs, screenshots,
     or chat messages.
   - Anyone with the token can impersonate your bot.
   - If it ever leaks, message BotFather with `/revoke` to kill it and
     issue a new one, then update the backend env var (Section B).
5. Optional but recommended polish via BotFather:
   - `/setdescription` — one or two sentences shown before the chat starts.
   - `/setabouttext` — short profile line.
   - `/setcommands` — paste this list (one `command - description` per line):
     `start, help, link, unlink, overview, watchlist, analyze, news,
     predictions, alerts, health, digest, pause, resume, status`.
6. Search for **your bot's username**, open the chat, and press
   **Start** (or send `/start`). At this point the bot cannot reply
   yet — the backend is not connected. That is expected.

## B. Backend configuration (environment variables)

Configure these in the **backend** environment only: locally in
`backend/.env`, in production in your host's env settings
(Render → Environment, etc.). **Restart the backend process after
changing any of them** — settings are read once at startup.

| Variable | Purpose | Mandatory? | Example placeholder | Restart? |
|---|---|---|---|---|
| `TELEGRAM_BOT_TOKEN` | BotFather token for the single central bot; enables the whole feature | Yes, to enable bot | *(from BotFather)* | Yes |
| `TELEGRAM_GROUP_CHAT_ID` | Central private notification group id (e.g. `-1001234567890`); empty disables group delivery | No | `-100…` | Yes |
| `TELEGRAM_VERIFICATION_SECRET` | Backend-only HMAC pepper for verification codes | Recommended | *(generate)* | Yes |
| `TELEGRAM_BOT_USERNAME` | Common bot username without `@`, for one-tap `t.me` deep-link connecting | No | `MarketPulseAI_Bot` | Yes |
| `TELEGRAM_WEBHOOK_SECRET` | Shared secret Telegram must echo (`X-Telegram-Bot-Api-Secret-Token`) | Yes in webhook mode | *(generate: `python -c "import secrets; print(secrets.token_urlsafe(32))"`)* | Yes |
| `TELEGRAM_MODE` | `webhook` (production) or `polling` (local dev only) | No (default `webhook`) | `webhook` | Yes |
| `TELEGRAM_DIGEST_TIME` | Local time for daily/weekly digests | No | `08:00` | Yes |
| `TELEGRAM_POLL_INTERVAL_SECONDS` | Polling cadence | No | `30` | Yes |
| `TELEGRAM_MARKET_SCAN_INTERVAL_MINUTES` | Stored-bar movement scan cadence | No | `15` | Yes |
| `TELEGRAM_DISPATCH_INTERVAL_SECONDS` | Delivery-queue processing cadence | No | `30` | Yes |
| `TELEGRAM_NORMAL_BATCH_DELAY_MINUTES` | Delay applied to NORMAL alerts (batching) | No | `15` | Yes |
| `TELEGRAM_MAX_SEND_ATTEMPTS` | Retries per delivery before `failed` | No | `3` | Yes |
| `DATABASE_URL` | Postgres (prod) / SQLite (local) connection | Yes (app-wide) | `postgresql+psycopg://...` | Yes |
| `SCHEDULER_ENABLED` | Allows background jobs to run | Yes for workers | `true` | Yes |

Notes:

- There is **no public backend URL env var**: you pass the full webhook
  URL once at registration time (Section C).
- Without `TELEGRAM_BOT_TOKEN` the feature is completely disabled and
  every other part of MarketPulse behaves exactly as before.
- A short token (< 20 chars) or webhook mode without a secret produces
  startup **warnings** in production validation — check backend logs.
- Full variable reference: `ENVIRONMENT_VARIABLES.md`.

## C. Webhook and hosting setup

**Production needs a public HTTPS URL.** Telegram cannot deliver updates
to `localhost`. The one fixed endpoint in the implementation is:

```
POST https://<your-backend-host>/api/telegram/webhook
```

(e.g. `https://marketpulseai-2jv4.onrender.com/api/telegram/webhook`).
Requests must carry the header `X-Telegram-Bot-Api-Secret-Token: <TELEGRAM_WEBHOOK_SECRET>`;
anything else gets 401. Replayed `update_id`s are dropped and commands
older than 10 minutes are ignored.

### Register the webhook (pick one way)

While logged into MarketPulse (your normal dashboard session/API key):

```bash
curl -X POST https://<your-backend-host>/api/telegram/webhook/set \
  -H "Authorization: Bearer <YOUR_DASHBOARD_TOKEN>" \
  -H "Content-Type: application/json" \
  -d '{"url": "https://<your-backend-host>/api/telegram/webhook"}'
```

The server attaches your configured
`TELEGRAM_WEBHOOK_SECRET` automatically — you never type it into
Telegram. (Equivalent direct call, token only in your shell history
env: `curl "https://api.telegram.org/bot<TOKEN>/setWebhook" -d url=<URL> -d secret_token=<SECRET>`.)

### Verify Telegram accepted it

```bash
curl https://<your-backend-host>/api/telegram/webhook/info -H "Authorization: Bearer <YOUR_DASHBOARD_TOKEN>"
# destination (same check, one call): /api/telegram/setup-status  (Section 4)
```

Look for your URL returned, `pending_update_count: 0`, and no recent
`last_error_message`. If the URL is empty, registration did not happen —
repeat the set call and read the error detail. `POST /api/telegram/webhook/delete`
removes it (needed before switching to polling).

### Inspect webhook errors

- `GET /api/telegram/webhook/info` → `last_error_message`,
  `last_error_date`, `pending_update_count` (growing = Telegram retrying
  because your endpoint errors or is unreachable).
- Backend logs: search for `Telegram webhook` (messages are sanitized;
  tokens/codes are never logged).
- SSL problems almost always mean: URL is `http://`, certificate is
  self-signed/expired, or a proxy strips the secret header or rewrites
  the POST body. Forward the body and that header unchanged.

### Local development (polling)

No public URL needed: set `TELEGRAM_MODE=polling`, ensure no webhook is
registered (`POST /api/telegram/webhook/delete` once if one was), and run
the scheduler (Section E). The bot polls `getUpdates` every
`TELEGRAM_POLL_INTERVAL_SECONDS`. Webhook and polling are mutually
exclusive in Telegram — never run both.

### Hosting requirements

Any host that runs the existing Docker/Python backend with a public
HTTPS domain works (Render/Fly/Railway/VPS). The webhook needs no extra
ports, websockets, or paid services. The scheduler must run somewhere
continuously (Section E) or alerts will queue but never send.

## D. Database setup

1. Back up first (`BACKUP_AND_RECOVERY.md`: `pg_dump` for Postgres).
   Never delete existing records to "start fresh".
2. From `backend/`, run the migrations:

```bash
alembic upgrade head
```

This adds exactly four tables at revision `e7b3c9a45d18`:
`telegram_links`, `telegram_link_codes`, `telegram_preferences`,
`telegram_deliveries`. Nothing existing is altered.

3. Verify:

```bash
alembic current          # expect: f3a9c8e2b714 (head)
# Postgres:  \dt telegram_*
# SQLite:    .tables | grep telegram
```

4. How linking is stored: there is **one common bot for all accounts**
   (one server-side `TELEGRAM_BOT_TOKEN`; accounts never create their own
   bots). One `telegram_links` row per account (unique per user, and
   unique per (user, chat) pair, `status=linked|unlinked`) — the same
   Telegram chat may link to several accounts, each with its own
   preferences and deliveries. Codes are stored only as peppered hashes
   in `telegram_link_codes` (10-minute, single-use, invalidated when a
   new code is issued), preferences are one row per user, and every
   send/suppression is a `telegram_deliveries` history row. Chat ids
   live only in the database and are never returned by the API.

## E. Background workers

The API server alone does **not** send queued alerts. You need the
scheduler running — either in-process (`SCHEDULER_ENABLED=true` with the
API, exactly one process) or as the dedicated worker:

```bash
cd backend
python -m app.workers.run_scheduler
```

(Run at most one scheduler against a database — a DB lease enforces
this; a second replica logs "Duplicate scheduler rejected".)

Telegram jobs in that scheduler:

| Job | Default cadence | Does what |
|---|---|---|
| `telegram_dispatch` | 30s | Sends due queued deliveries; retries with back-off |
| `telegram_market_scan` | 15 min | Finds stored-bar price moves / volume spikes on watchlisted instruments |
| `telegram_briefings` | 15 min check | Sends daily/weekly digests and India/US close summaries when due and data exists |
| `telegram_poll` | 30s, polling mode only | Fetches Telegram updates for commands |

Verify: `GET /api/telegram/setup-status` → `worker.running=true`,
`lease_valid=true`, each `telegram_jobs[].last_run_at` advancing; or
watch the worker log line `Dedicated scheduler worker running with N jobs`.

If the backend runs but workers are stopped: in webhook mode the bot
still **replies to commands** (handled in the request) but queued
notifications pile up unsent, market scans/briefings never run, and in
polling mode the bot appears completely dead.

## F. Account linking (exact workflow)

1. Start the bot chat (Section A, step 6).
2. Log into MarketPulse AI in your browser.
3. Open the **Telegram** page (left sidebar, System group).
4. Click **Connect Telegram**. A 10-character one-time verification code
   appears (valid 5 minutes, rate-limited). Only its HMAC hash is stored.
5. Verify your identity with the central bot: tap **Open bot & verify**
   (opens `t.me/<TELEGRAM_BOT_USERNAME>?start=YOURCODE`), or personally
   send the code to the bot. The bot binds your numeric Telegram ID to
   this account — usernames are never trusted for identity. Then use
   **Join private group**: the bot sends a single-use join-request
   invite; only requests from your verified Telegram ID are approved.
   (Legacy `/link CODE` chat linking still works for direct messages.)
6. Verify: the Telegram page now shows **linked · @yourusername**, and
   click **Send test message** — the test must arrive in Telegram and
   appear in the delivery history on the same page.
7. Test isolation deliberately: from a *second* Telegram account/chat,
   send `/news` — it must answer "not linked" and show nothing.
   A chat linked to account A can never see account B's watchlist,
   preferences, or deliveries.
8. Unlink any time: `/unlink` in Telegram, or Settings → Telegram →
   **Unlink chat**. Pending deliveries to that chat are then suppressed.

## G. Notification configuration

Everything is on the Telegram settings page (and mirrored by
`/alerts` in Telegram). Defaults are usable with zero configuration.

| You want | Setting | Notes ( actual behaviour ) |
|---|---|---|
| Market alerts | Category `market` + watchlist instruments + `min_price_move_pct` (default 5%) | Scans **stored** daily bars only; price-move and ≥3× volume-spike triggers. No stored bars → no alerts (honest, not live quotes). |
| Financial news | Category `news` | Mirrors in-app event notifications (watchlist match / high relevance / verified high-impact rules in dashboard notification settings). |
| AI research / prediction notifications | Category `research` | Mirrors new-prediction and prediction-outcome notifications; dashboard thresholds `notify_on_new_predictions`, `min_confidence`, `min_impact` still apply. Always labelled model output, uncalibrated unless marked. |
| Provider-health alerts | Category `health` | Mirrors provider-warning and data-quality notifications — **enable those toggles in dashboard notification settings too**; Telegram only mirrors notifications that are created. |
| Daily briefings | Category `briefings` + digest frequency (`daily`/`weekly`/`off`) + `TELEGRAM_DIGEST_TIME` | India-close (15:35 IST) and US-close (16:05 ET) summaries included when due; nothing sent if no stored data exists. Briefings bypass the priority floor by design. |
| Frequency / batching | Priority floor + `TELEGRAM_NORMAL_BATCH_DELAY_MINUTES` | CRITICAL/HIGH immediate; NORMAL delayed by the batch window; LOW scheduled for digest time. |
| Cooldowns | `cooldown_minutes` (default 60) | Same instrument + category repeats inside the window are recorded as suppressed. |
| Quiet hours | start/end `HH:MM` + timezone (default `Asia/Kolkata`) | Non-CRITICAL alerts are delayed until quiet end, not dropped. CRITICAL always passes. |
| Pause/resume | Page buttons, `/pause`, `/resume` | Paused = everything recorded as suppressed, nothing sent. |

All 15 commands: `/start /help /link /unlink /overview /watchlist
/analyze SYMBOL` (or `SYMBOL:EXCHANGE`) `/news /predictions /alerts
/health /digest /pause /resume /status`.

---

## Manual verification checklist — tick every box yourself

- [ ] Bot created through BotFather; `/start` sent to it.
- [ ] Bot token configured securely in the backend env only (never in chat/Git).
- [ ] Backend configuration loaded (`/api/health/ready` → ready; check startup logs for telegram warnings).
- [ ] Database migrations successful (`alembic current` → `e7b3c9a45d18 (head)`).
- [ ] Backend running (`/api/health/live` → `{"status":"live"}`).
- [ ] Background workers running (`/api/telegram/setup-status` → `worker.running=true`, telegram job `last_run_at` advancing).
- [ ] Webhook (production) or polling (local) operational (`setup-status` → telegram_api reachable; webhook configured or mode=polling).
- [ ] Telegram account successfully linked (`/link CODE` → "Linked.").
- [ ] Test message received (page button **and** the Telegram phone/desktop).
- [ ] `/overview` command works and shows stored-data caveats.
- [ ] `/watchlist` shows your instruments (add one in the dashboard first if empty).
- [ ] `/news` works when stored events exist (otherwise it says so plainly).
- [ ] `/predictions` works when current predictions exist.
- [ ] `/health` works (database/connectors/market-data lines).
- [ ] Notification preferences save correctly (change one, reload page, value persists).
- [ ] Pause/resume works (`/pause` → suppressed delivery row; `/resume` → sends again).
- [ ] Duplicate notifications are suppressed (same alert twice → one delivery row; cooldown suppresses rapid repeats).
- [ ] Unauthorized users cannot access your information (second unlinked Telegram chat gets "not linked" for every data command).

## Setup-status checker

`GET /api/telegram/setup-status` (authenticated) answers in one call:
token configured?, Telegram API (`getMe`) reachable?, webhook
registered + pending count + last Telegram-side error (webhook mode) or
polling mode, database state, scheduler running/lease + per-job last
runs, and dispatcher settings. It never returns the token, webhook
secret, linking codes, or chat ids, and it sends **no** notification.

```bash
curl https://<your-backend-host>/api/telegram/setup-status \
  -H "Authorization: Bearer <YOUR_DASHBOARD_TOKEN>"
```

## Diagnostics — problem → cause → diagnose → safe fix

| Problem | Likely cause | Diagnose (exact check) | Safe fix |
|---|---|---|---|
| Invalid bot token | Copied wrong/from wrong bot, revoked, or truncated | `GET /api/telegram/setup-status` → `telegram_api.reachable=false` with a 401-ish detail; backend logs show sanitized Telegram errors | Re-copy from BotFather (or `/revoke` + new token), update env, restart backend. Never commit the token. |
| Bot not responding at all | Backend down, mode mismatch (webhook vs polling), or workers stopped (polling) | `setup-status`: `telegram_api.reachable`, `webhook.configured`/mode, `worker.running`; send one command and watch backend logs | Fix reachability/mode (Section C), start scheduler (`python -m app.workers.run_scheduler`), re-test with `/start`. |
| Webhook registration failure | Non-HTTPS URL, wrong host/path, or Telegram rejects the URL | `POST /api/telegram/webhook/set` error detail; then `GET /api/telegram/webhook/info` | Use the exact public `https://<host>/api/telegram/webhook`; fix DNS/TLS first, then re-register. |
| HTTPS / SSL issues | `http://` URL, expired/self-signed cert, proxy stripping the secret header or rewriting the POST body | `webhook/info` → `last_error_message` mentions SSL/TLS; `curl -v https://<host>/api/health/live` from outside | Valid public cert (host's default TLS), forward body + `X-Telegram-Bot-Api-Secret-Token` untouched. |
| Database migration errors | Wrong `DATABASE_URL`, DB unreachable, or running old code against new schema | `alembic current`; backend startup log lines about schema; `/api/health/ready` | Fix `DATABASE_URL`, take backup, run `alembic upgrade head` from `backend/`. Never delete records or stamp manually to force past an error. |
| Background worker not running | Scheduler disabled/not started, or lease held by a dead process | `setup-status` → `worker.running=false` / stale `last_run_at`s; worker process logs | Start exactly one scheduler (in-process `SCHEDULER_ENABLED=true` or `python -m app.workers.run_scheduler`). |
| Linking code expired/rejected | Older than 10 min, already used, or a newer code was issued meanwhile | Bot reply text; generate a code and watch `expires_at` on screen | Generate a fresh code and send `/link NEWCODE` promptly. Codes are single-use by design. |
| Notifications not being delivered | Paused, quiet hours, category off, below priority floor, no link, or workers stopped | Delivery history table (suppressed rows name the reason) + `setup-status` dispatcher/worker fields | Unpause, widen quiet hours end, enable the category, lower floor, re-link if needed, start workers. |
| Telegram rate limits (429) | Bursts from scans/dispatch | Delivery rows `failed`/`deferred` with "rate limit" errors; `attempts` climbing | Automatic: dispatcher honours `retry_after`. Reduce flood sources (higher min-move %, longer scan interval) if it persists. |
| Missing market data in alerts/answers | No stored bars for the instrument (never ingested/imported) | Dashboard stock page shows no bars; `/analyze` says "No stored price bars" | Ingest or CSV-import bars (`CSV_IMPORT.md`); alerts only ever use stored bars. |
| Provider API failure (health alerts missing/odd) | Provider disabled/unconfigured (e.g. Yahoo opt-in off), provider down | `/health` command output; connector-health page; `setup-status` database line is separate — check Sources/Connector Health pages | Fix provider config per `DATA_SOURCES_AND_QUOTAS.md`; restricted feeds need licensed access — the bot reports unavailability rather than inventing data. |
| Missing predictions | No event matched+model run yet for that instrument | `/predictions` says none stored; dashboard predictions page empty | Run ingestion/model flows as usual; the bot cannot invent predictions. Synthetic/demo predictions are excluded from real classification. |
| Duplicate alerts | Producers re-run (dedup is per user+key; cooldown separate) | Delivery history: same `dedup_key` should appear once; check `attempts` vs distinct rows | Expected suppression is automatic. If genuinely new rows repeat, raise `cooldown_minutes` and check the scan interval — do not delete history rows. |

## Security notes

- Tokens and codes: token only in backend env; codes hashed
  (peppered SHA-256), 10-minute single-use, superseded by newer codes.
- Chat ids are stored server-side and never returned by the API; the UI
  shows only linked status + username.
- Every data command checks the link first; watchlists, preferences and
  deliveries are always scoped to the linked user. The bot is common to
  all accounts, and one chat may link to several accounts — but a chat
  can only ever act on an account by redeeming a fresh code issued to
  that account's authenticated session, and each account's data stays
  scoped to its own rows. `/unlink` disconnects the chat from all
  accounts at once.
- Link/unlink/webhook/preference changes are written to the audit log
  (without codes or chat ids).

**Setup is complete only when you have personally ticked the checklist
above and received a real test message in Telegram.**
