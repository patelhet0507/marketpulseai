# MarketPulseAI — Telegram Group Bot Setup & Configuration Guide

**Implementation-specific operational manual.** This guide is based strictly on the actual MarketPulseAI codebase — environment variables, API endpoints, database models, scheduler jobs, permission logic, and workflows as implemented. No generic Bot API tutorial content.

**Research-only platform.** The system must not execute trades or provide automated trading functionality. All Telegram messages carry the footer: *"Research information only - not a trade instruction."*

---

## PHASE 1 — Implementation Audit

### 1.1 What is already implemented

| Component | File | Status | Details |
|---|---|---|---|
| Bot API client (direct httpx, no python-telegram-bot) | `backend/app/services/telegram_client.py` | ✅ Implemented | `send_message`, `get_updates`, `set_webhook`, `delete_webhook`, `get_webhook_info`, `get_me`, `create_chat_invite_link`, `revoke_chat_invite_link`, `approve_chat_join_request`, `decline_chat_join_request`, `ban_chat_member`, `unban_chat_member`. Token scrubbed from logs/errors. |
| Webhook receiver (Telegram → MarketPulse) | `backend/app/api/routes/telegram.py` (`POST /api/telegram/webhook`) | ✅ Implemented | Authenticated by `X-Telegram-Bot-Api-Secret-Token` header. Replay-guard on `update_id`. Stale-message filter (>600s). Routes updates through `handle_update()`. |
| Webhook management (set/info/delete) | `backend/app/api/routes/telegram.py` | ✅ Implemented | `POST /api/telegram/webhook/set`, `GET /api/telegram/webhook/info`, `POST /api/telegram/webhook/delete`. Requires API key authentication. |
| Polling receiver (local dev only) | `backend/app/workers/scheduler.py` (`telegram_poll_job`) | ✅ Implemented | Runs every 30s when `TELEGRAM_MODE=polling`. Calls `getUpdates`. Only for local development; production should use webhook. |
| Command handlers (/start, /help, /link, /unlink, /overview, etc.) | `backend/app/services/telegram_commands.py` | ✅ Implemented | 14 commands. `/start`, `/link CODE` for chat linking; `/help`, `/status`, `/overview`, `/watchlist`, `/analyze`, `/news`, `/predictions`, `/alerts`, `/health`, `/digest`, `/pause`, `/resume`, `/unlink`. |
| Verification code flow (identity binding) | `backend/app/services/telegram.py` | ✅ Implemented | 5-minute single-use codes, HMAC-hashed, rate-limited (3/min), bound to Telegram numeric user ID (not username). |
| Group invitation (email-delivered, one-time, join-request) | `backend/app/services/telegram.py` + `backend/app/api/routes/telegram.py` | ✅ Implemented | `create_group_invitation()` creates `creates_join_request=true`, `member_limit=1`, 10-min expiry link. Link is **emailed only** to the account's registered email (never returned in API/chat). Join request validated against verified Telegram numeric ID. Link revoked after successful approval. |
| Per-account chat linking | `backend/app/services/telegram.py` | ✅ Implemented | Single-use 10-min linking code binds a Telegram chat to a MarketPulse account. Same chat may link to multiple accounts. |
| Personal bot support (per-account) | `backend/app/services/telegram.py` (`resolve_telegram_token`) | ✅ Implemented | Account can connect their own bot token (encrypted at rest). Falls back to platform bot (`TELEGRAM_BOT_TOKEN`). |
| Notification dispatch (per-user chats) | `backend/app/services/telegram_dispatch.py` (`process_pending`) | ✅ Implemented | Sends due `TelegramDelivery` rows to linked chats. Respects quiet hours, pause, category filters, priority floor, cooldowns. Telegram 429 back-off. |
| Centralized group delivery | `backend/app/services/telegram_dispatch.py` (`process_group_pending`) | ✅ Implemented | Sends `TelegramGroupDelivery` rows to the common group chat. All priorities. Dedup-keyed. |
| Scheduler jobs (Telegram) | `backend/app/workers/scheduler.py` | ✅ Implemented | `telegram_dispatch` (30s), `telegram_market_scan` (15min), `telegram_briefings` (15min), `telegram_poll` (30s if polling mode). Singleton DB lease prevents duplicate scheduler processes. |
| Frontend Telegram settings UI | `frontend/src/pages/telegram-page.tsx` | ✅ Implemented | Status, link code, verification code, group invite (email-delivered), preferences, test message, deliveries table. |
| API endpoints (management, auth-protected) | `backend/app/api/routes/telegram.py` | ✅ Implemented | `/telegram/status`, `/telegram/link-code`, `/telegram/verification-code`, `/telegram/identity`, `/telegram/group-invite`, `/telegram/preferences`, `/telegram/pause`, `/telegram/resume`, `/telegram/test`, `/telegram/deliveries`, `/telegram/unlink`, `/telegram/bot-token`, `/telegram/admin/overview`, `/telegram/webhook/*`. |
| Database models (11 tables) | `backend/app/models/telegram.py` | ✅ Implemented | `telegram_links`, `telegram_bot_configs`, `telegram_link_codes`, `telegram_identities`, `telegram_verifications`, `telegram_memberships`, `telegram_group_deliveries`, `telegram_preferences`, `telegram_deliveries`, plus migration `e9f8a0b1c2d3` (`invite_link` column). |
| Environment variable validation | `backend/app/core/config.py` | ✅ Implemented | `telegram_configured` property = `bool(telegram_bot_token)`. All vars have defaults (empty string). |
| Setup status endpoint | `backend/app/api/routes/telegram.py` (`GET /api/telegram/setup-status`) | ✅ Implemented | Readiness check: bot reachable, webhook configured, database, scheduler, telegram jobs. No secrets revealed. |

### 1.2 What is partially implemented

| Component | Gap |
|---|---|
| Webhook URL registration | The `/api/telegram/webhook/set` endpoint exists, but you must manually call it after deploying. The webhook URL is `https://<your-backend>/api/telegram/webhook`. |
| Bot admin permissions in group | The code calls `approveChatJoinRequest`, `createChatInviteLink`, `revokeChatInviteLink`, `sendMessage`. The bot must be added as an administrator with these permissions manually in Telegram. |
| SMTP for invitation email | `send_group_invite_email()` requires SMTP configured (`SMTP_HOST`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM`). Without SMTP, the invitation email cannot be delivered and the flow degrades gracefully (link revoked, error returned). |
| Group migration / chat ID changes | The code stores `group_chat_id` as a string. No automatic handling of Telegram supergroup migration (old chat ID → new chat ID). |

### 1.3 What is missing (not implemented)

| Feature | Status |
|---|---|
| Bot commands registered via `/setcommands` with BotFather | Not automated. You must manually configure commands in BotFather if desired. The code responds to commands but does not register them with Telegram. |
| Bot description / about text via Bot API | Not automated. Set manually in BotFather. |
| Automatic group chat ID discovery | Not implemented. You must manually obtain the group chat ID and set `TELEGRAM_GROUP_CHAT_ID`. |
| Polling in production | Supported by code but documented as local-dev only. Production must use webhook. |
| Multi-bot / per-account webhook routing for group | Group delivery always uses the platform bot (`TELEGRAM_BOT_TOKEN`), not personal bots. |
| Rate-limit handling beyond 429 back-off | Code handles 429 with retry-after. No proactive rate-limit pre-checking. |
| Webhook SSL certificate upload | Not needed (Telegram webhooks use HTTPS URLs, no self-signed cert support in code). |

---

## PHASE 2 — Telegram Account and Bot Setup (in Telegram)

Perform these steps **inside the Telegram app**. Do not paste tokens into chat, code, or Git.

### Step 1 — Open BotFather
1. Open Telegram.
2. Search for `@BotFather` (verified, blue checkmark).
3. Click **Start** or send `/start`.
4. You will see a list of commands.

### Step 2 — Create a bot (if you don't already have one)
1. In the BotFather chat, send: `/newbot`
2. BotFather asks: *"Alright, a new bot. How are we going to call it? Please choose a name for your bot."*
3. Enter a display name, e.g. `MarketPulse AI` (this is the display name users see).
4. BotFather asks: *"Good. Now let's choose a username for your bot. It must end in `bot`."*
5. Enter a username, e.g. `MarketPulseAI_bot` (must be unique, end in `bot`).
6. BotFather replies with:
   - A confirmation message
   - **Your bot token** (e.g. `123456789:ABCdefGHIjklMNOpqrsTUVwxyz`) — **copy this immediately**. It is shown only once.
   - A link to your bot (e.g. `t.me/MarketPulseAI_bot`)

**Successful completion:** BotFather displays the token. Save it somewhere secure (password manager). You will set it as `TELEGRAM_BOT_TOKEN` in the backend environment.

**Common mistake:** Losing the token. If lost, use `/token` in BotFather to generate a new one (invalidates the old).

### Step 3 — Configure bot name, description, and about text
1. In BotFather, send: `/mybots`
2. Select your bot.
3. Select **Edit Bot** → **Edit Name** (optional, to change display name later).
4. Select **Edit Bot** → **Edit Description** — enter something like: *"MarketPulse AI financial intelligence bot. Research information only — not a trade instruction."*
5. Select **Edit Bot** → **Edit About** — enter a short description.
6. Select **Edit Bot** → **Edit Botpic** (optional) to upload an avatar.

**Successful completion:** Bot profile shows your custom description and about text.

### Step 4 — Configure bot commands (optional but recommended)
1. In BotFather, select your bot → **Edit Bot** → **Edit Commands**.
2. Send the command list, one per line or comma-separated:
   ```
   start - Welcome and linking instructions
   help - List available commands
   link CODE - Link this chat to your MarketPulse account
   unlink - Disconnect this chat
   status - Connection and notification status
   pause - Pause notifications
   resume - Resume notifications
   overview - Stored market overview
   watchlist - Your tracked instruments
   analyze SYMBOL - Price/prediction summary
   news - Latest financial news
   predictions - Model predictions
   alerts - View or toggle alert preferences
   health - Pipeline and provider health
   digest - Intelligence briefing
   ```
3. Send the list.

**Successful completion:** Commands appear as suggestions when users type `/` in the bot chat.

**Note:** This is optional. The code responds to these commands regardless of whether they are registered with BotFather. Registering them only improves discoverability.

### Step 5 — Understand privacy mode
1. In BotFather, select your bot → **Bot Settings** → **Group Privacy**.
2. For a **private group** where you want the bot to receive all messages: **Disable** privacy mode.
3. For the MarketPulseAI flow: The bot primarily needs to:
   - Receive `/link CODE` and verification codes in **private chats** (privacy mode doesn't affect private chats).
   - Receive `chat_join_request` updates in the **group** (this works regardless of privacy mode — join requests are always delivered to admins).
   - Receive `/start` in private chats.

**Recommendation:** Leave privacy mode **enabled** (default) for security. The bot does not need to read all group messages — it only needs to process join requests, which Telegram delivers to administrators regardless of privacy settings.

### Step 6 — Add the bot to your Telegram group
1. Open your existing Telegram group (or create a new one).
2. Go to **Group Info** → **Add Members**.
3. Search for your bot's username (e.g. `@MarketPulseAI_bot`).
4. Add the bot.

**Successful completion:** The bot appears in the group member list.

### Step 7 — Give the bot minimum required administrator permissions
1. In the group, go to **Group Info** → **Administrators** → **Add Admin**.
2. Select your bot.
3. Grant **only** these permissions:
   - ✅ **Pin messages** (optional, not used by code)
   - ✅ **Manage chat** (needed for `approveChatJoinRequest` / `declineChatJoinRequest`)
   - ❌ Delete messages — NOT needed
   - ❌ Ban users — NOT needed
   - ❌ Add new admins — NOT needed
   - ❌ Change group info — NOT needed
   - ❌ Invite users via link — The bot creates invite links via `createChatInviteLink`, which requires administrator rights with **invite users** permission in some Telegram versions. If the invite link creation fails, grant this permission temporarily, then revoke it.

**Minimum required:** Administrator with **manage chat** rights (to approve/decline join requests). **Invite users via link** if `createChatInviteLink` returns a permissions error.

**Successful completion:** Bot is listed as an administrator with the selected permissions.

### Step 8 — Obtain the group's numeric chat ID
The group chat ID is required for `TELEGRAM_GROUP_CHAT_ID`. It is a negative number for supergroups (e.g. `-1001234567890`).

**Method A — Use a trusted ID bot (recommended, safest):**
1. In Telegram, search for `@userinfobot` or `@getmyid_bot`.
2. Start the bot and send it a message.
3. Forward any message from your group to the ID bot.
4. The bot replies with the chat ID (negative number for supergroups).

**Method B — Use the bot itself (requires webhook to be active):**
1. Complete Phases 2–4 first (set `TELEGRAM_BOT_TOKEN`, `TELEGRAM_WEBHOOK_SECRET`, deploy, set webhook).
2. Send any message to the group.
3. Call `GET /api/telegram/setup-status` (authenticated) — check `webhook.pending_update_count` and `last_error_message`.
4. Or check Telegram webhook info via Bot API: `https://api.telegram.org/bot<TOKEN>/getWebhookInfo`.

**Important:** Group chat IDs for supergroups are **negative** (e.g. `-1001234567890`). The code stores this as a string. Do not strip the minus sign.

**Successful completion:** You have a numeric chat ID like `-1001234567890`.

### Step 9 — Configure whether the bot responds to commands, messages, or both
The MarketPulseAI bot responds to:
- **Private messages:** `/start`, `/link CODE`, verification codes (5–64 chars, single token), `/help`, `/unlink`, and all commands if the chat is linked.
- **Group join requests:** `chat_join_request` updates — validated against verified Telegram numeric ID.

The bot does **not** need to read regular group messages. Privacy mode can remain enabled.

### Step 10 — Test that the bot can send messages to the group
1. Complete Phase 3 (set `TELEGRAM_BOT_TOKEN` and `TELEGRAM_WEBHOOK_SECRET` in backend).
2. Deploy to Render (or run locally).
3. Set the webhook (see Phase 5).
4. As an authenticated MarketPulse user, call `POST /api/telegram/test` — this sends a test message to your **linked private chat** (not the group).
5. To test group delivery, trigger a community-safe notification (e.g. via `/api/telegram/admin/overview` or wait for the scheduler's group dispatch job).

**Successful completion:** Test message arrives in your private chat. Group notifications appear in the private group.

### Step 11 — Test whether it can receive updates from the group
1. With the webhook set, send `/start` to the bot in a **private chat**.
2. The bot should reply with welcome/linking instructions.
3. In the **group**, the bot should receive `chat_join_request` updates when someone clicks an invitation link.

**Successful completion:** Bot replies to `/start` in private chat. Group join requests are processed (approved/declined based on verification).

### Step 12 — Handle group migration or chat ID changes
If Telegram migrates the group to a supergroup with a new chat ID:
1. Obtain the new chat ID (Step 8).
2. Update `TELEGRAM_GROUP_CHAT_ID` in the backend environment.
3. Redeploy the backend.
4. Update existing `telegram_memberships.group_chat_id` rows if needed (manual database operation, outside the scope of this guide — the code does not auto-migrate).

**Common mistake:** Using the old chat ID after migration. The bot will stop receiving join requests and cannot send to the group.

---

## PHASE 3 — Exact Environment Variables

All Telegram-related variables are in `backend/app/core/config.py` and documented in `.env.example`. Non-Telegram variables required for Telegram functionality are also listed.

### 3.1 Telegram-related environment variables

| Variable | Required? | Exact purpose | Where to obtain value | Where to configure |
|---|---|---|---|---|
| `TELEGRAM_BOT_TOKEN` | Yes (for any Telegram feature) | Bot API token from BotFather. Used by the platform bot for all Telegram API calls. | @BotFather → `/newbot` → token string | Render backend env + local `.env`. **Secret.** |
| `TELEGRAM_BOT_USERNAME` | No (recommended) | Bot username without `@`, used for deep-link URLs (`t.me/<username>?start=CODE`). | @BotFather → bot username | Render backend env + local `.env`. Not a secret. |
| `TELEGRAM_GROUP_CHAT_ID` | Yes (for group notifications) | Numeric supergroup chat ID (negative, e.g. `-1001234567890`). | ID bot forwarding a group message | Render backend env + local `.env`. Not a secret. |
| `TELEGRAM_MODE` | No | `webhook` (production) or `polling` (local dev only). Default: `webhook`. | You decide | Render backend env + local `.env`. Not a secret. |
| `TELEGRAM_WEBHOOK_SECRET` | Yes (for webhook mode) | Random secret string. Sent as `X-Telegram-Bot-Api-Secret-Token` header by Telegram. Must match what you set via `setWebhook`. | Generate randomly (`secrets.token_urlsafe(32)`) | Render backend env + local `.env`. **Secret.** |
| `TELEGRAM_VERIFICATION_SECRET` | No (recommended) | HMAC pepper for verification-code digests. Falls back to `TOKEN_HASH_PEPPER` if unset. | Generate randomly | Render backend env + local `.env`. **Secret.** |
| `TELEGRAM_POLL_INTERVAL_SECONDS` | No | Polling interval in seconds (polling mode only). Default: `30`. | N/A | Render backend env + local `.env`. Not a secret. |
| `TELEGRAM_MARKET_SCAN_INTERVAL_MINUTES` | No | Market scan job interval. Default: `15`. | N/A | Render backend env + local `.env`. Not a secret. |
| `TELEGRAM_DISPATCH_INTERVAL_SECONDS` | No | Delivery dispatch job interval. Default: `30`. | N/A | Render backend env + local `.env`. Not a secret. |
| `TELEGRAM_NORMAL_BATCH_DELAY_MINUTES` | No | Batch delay for NORMAL-priority messages. Default: `15`. | N/A | Render backend env + local `.env`. Not a secret. |
| `TELEGRAM_MAX_SEND_ATTEMPTS` | No | Max send attempts before marking failed. Default: `3`. | N/A | Render backend env + local `.env`. Not a secret. |
| `TELEGRAM_DIGEST_TIME` | No | Daily digest time (HH:MM). Default: `08:00`. | N/A | Render backend env + local `.env`. Not a secret. |

### 3.2 Non-Telegram variables required for Telegram functionality

| Variable | Required? | Exact purpose | Where to configure |
|---|---|---|---|
| `SMTP_HOST` | Yes (for group invitation email) | SMTP server host. Required for `send_group_invite_email()`. | Your email provider (Gmail, SendGrid, Mailgun, SES, Postmark). **Secret.** |
| `SMTP_PORT` | Yes (for group invitation email) | SMTP port (587 for STARTTLS, 465 for SSL). | Your email provider. Not a secret. |
| `SMTP_USER` | Yes (for group invitation email) | SMTP username / API key. | Your email provider. **Secret.** |
| `SMTP_PASSWORD` | Yes (for group invitation email) | SMTP password / app password. | Your email provider. **Secret.** |
| `SMTP_FROM` | Yes (for group invitation email) | Verified sender email address. | Your email provider. Not a secret. |
| `SMTP_USE_TLS` | Yes (for group invitation email) | Enable STARTTLS. Default: `true`. | Your email provider. Not a secret. |
| `FRONTEND_URL` | No | Public frontend URL for password-reset links (not used for Telegram invites, but part of auth). | Your Vercel/frontend URL. Not a secret. |
| `DATABASE_URL` | Yes (all features) | PostgreSQL connection URL. Stores Telegram links, identities, memberships, deliveries. | Neon/Aiven/Render Postgres. **Secret.** |
| `AUTH_SECRET_KEY` | Yes (all features) | JWT signing secret. Required for authenticated API access to Telegram endpoints. | Generate randomly. **Secret.** |

### 3.3 Classification

**Already configured (in code/defaults):**
- `TELEGRAM_MODE=webhook` (default in config)
- `TELEGRAM_POLL_INTERVAL_SECONDS=30`
- `TELEGRAM_MARKET_SCAN_INTERVAL_MINUTES=15`
- `TELEGRAM_DISPATCH_INTERVAL_SECONDS=30`
- `TELEGRAM_NORMAL_BATCH_DELAY_MINUTES=15`
- `TELEGRAM_MAX_SEND_ATTEMPTS=3`
- `TELEGRAM_DIGEST_TIME=08:00`

**You need to configure (Render + local):**
- `TELEGRAM_BOT_TOKEN` (from @BotFather)
- `TELEGRAM_BOT_USERNAME` (from @BotFather)
- `TELEGRAM_GROUP_CHAT_ID` (from ID bot)
- `TELEGRAM_WEBHOOK_SECRET` (generate randomly)
- `TELEGRAM_VERIFICATION_SECRET` (generate randomly, optional)

**You need to configure (for invitation email):**
- `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM`, `SMTP_USE_TLS`

**Must remain unchanged:**
- All variable **names** (do not rename them)

**Redeployment required when changing:**
- Any `TELEGRAM_*` variable (restart backend to pick up new settings)
- Any SMTP variable (restart backend)

---

## PHASE 4 — MarketPulseAI Application Configuration

### 4.1 Connecting the Telegram bot (platform level)

| Action | Where | How |
|---|---|---|
| Set bot token | Render backend env | `TELEGRAM_BOT_TOKEN=<token from @BotFather>` |
| Verify bot is reachable | API | `GET /api/telegram/setup-status` (authenticated) → `telegram_api.reachable` should be `true` |
| Set webhook | API | `POST /api/telegram/webhook/set` with body `{"url": "https://<your-backend>/api/telegram/webhook"}` |
| Verify webhook | API | `GET /api/telegram/webhook/info` → `configured: true`, `url_host` matches your backend |

### 4.2 Registering or authorizing the group

| Action | Where | How |
|---|---|---|
| Set group chat ID | Render backend env | `TELEGRAM_GROUP_CHAT_ID=-1001234567890` |
| Verify group configured | API | `GET /api/telegram/setup-status` → `group_configured: true` |
| Verify bot is admin in group | Manual | Check Telegram group → Administrators → your bot is listed with admin rights |
| Verify bot can create invite links | Manual | In MarketPulse, a verified user requests a group invite; if it succeeds, the bot has invite-link permission |

### 4.3 User-to-Telegram account linking

| Action | Where | How |
|---|---|---|
| Generate linking code | Frontend → Telegram page → "Generate linking code" | `POST /api/telegram/link-code` |
| Send code to bot | Telegram app | Open bot (`t.me/<username>`), send `/link CODE` or tap the "Connect in Telegram" deep link |
| Verify link status | Frontend → Telegram page → Connection badge | `GET /api/telegram/status` → `linked: true` |
| Unlink chat | Frontend → Telegram page → "Unlink chat" | `DELETE /api/telegram/link` |

### 4.4 Group verification (identity verification → group membership)

| Action | Where | How |
|---|---|---|
| Generate verification code | Frontend → Telegram page → "Connect Telegram" | `POST /api/telegram/verification-code` |
| Send code to bot | Telegram app | Send the code personally to the bot (private chat) |
| Bot replies | Telegram app | Bot confirms verification and says invitation was emailed |
| Check email | Email inbox | Subject: "Your MarketPulseAI Telegram Group Invitation". Contains one-time link (10-min expiry). |
| Open invitation link | Telegram app | Click the link with the **same verified Telegram account** |
| Join request processed | Backend (webhook) | Bot validates Telegram numeric ID against verified identity, approves or declines |
| Verify membership | Frontend → Telegram page → Group badge | `GET /api/telegram/status` → `membership_status: "joined"` |
| Request fresh invitation | Frontend → Telegram page → "Email me a group invitation" | `POST /api/telegram/group-invite` (invalidates previous) |

### 4.5 Configuring which notifications go to the group

| Action | Where | How |
|---|---|---|
| Group notification triggers | Code (`backend/app/services/telegram_dispatch.py`) | `GROUP_SAFE_TRIGGERS = frozenset({"event", "new_prediction", "prediction_outcome", "provider_warning", "data_quality_warning"})`. Only notifications with `meta.community_safe=True` or matching trigger go to the group. |
| Per-user preferences | Frontend → Telegram page → Preferences | `PUT /api/telegram/preferences` — categories, minimum_priority, quiet hours, timezone, digest frequency, cooldown |
| Group delivery status | API (admin) | `GET /api/telegram/admin/overview` (requires `SETTINGS_MANAGE` permission) → `pending_deliveries`, `failed_deliveries` |

### 4.6 Configuring notification severity

| Action | Where | How |
|---|---|---|
| Minimum priority per user | Frontend → Telegram page → Preferences | `minimum_priority`: CRITICAL, HIGH, NORMAL, LOW |
| Group delivery priority | Code | All priorities go to group (no per-user filtering for group). Priority markers: CRITICAL, HIGH, MEDIUM, LOW |

### 4.7 Duplicate suppression

| Action | Where | How |
|---|---|---|
| Per-user dedup | Code (`enqueue_alert`) | `dedup_key` unique per `(user_id, dedup_key)`. Re-enqueue returns existing row. |
| Group dedup | Code (`enqueue_group_alert`) | `dedup_key` unique globally. Re-enqueue returns existing row. |
| Cooldown | Code (`_cooldown_hit`) | `cooldown_minutes` (default 60) prevents repeat alerts for same instrument+category. |

### 4.8 Alert frequency and digests

| Action | Where | How |
|---|---|---|
| Digest frequency | Frontend → Preferences | `digest_frequency`: off, daily, weekly |
| Digest time | Env | `TELEGRAM_DIGEST_TIME` (default `08:00`) |
| Normal batch delay | Env | `TELEGRAM_NORMAL_BATCH_DELAY_MINUTES` (default `15`) |
| Max send attempts | Env | `TELEGRAM_MAX_SEND_ATTEMPTS` (default `3`) |

### 4.9 Commands and controls

| Command | Where | What it does |
|---|---|---|
| `/start` | Telegram private chat | Welcome message, linking instructions |
| `/help` | Telegram private chat | Lists all commands |
| `/link CODE` | Telegram private chat | Links chat to your MarketPulse account |
| `/unlink` | Telegram private chat | Disconnects chat |
| `/status` | Telegram private chat | Connection and notification status |
| `/pause` | Telegram private chat | Pause notifications |
| `/resume` | Telegram private chat | Resume notifications |
| `/overview` | Telegram private chat | Stored market overview |
| `/watchlist` | Telegram private chat | Your tracked instruments |
| `/analyze SYMBOL` | Telegram private chat | Price/prediction summary |
| `/news` | Telegram private chat | Latest financial news |
| `/predictions` | Telegram private chat | Model predictions |
| `/alerts` | Telegram private chat | View or toggle alert preferences |
| `/health` | Telegram private chat | Pipeline and provider health |
| `/digest` | Telegram private chat | Intelligence briefing |

### 4.10 Ensuring unauthorized groups cannot receive private user information

| Protection | Implementation |
|---|---|
| Group receives only community-safe notifications | `is_group_safe()` checks `meta.community_safe=True` or trigger in `GROUP_SAFE_TRIGGERS` |
| No private account data in group messages | `format_group_message()` only includes title, body, category, priority, footer |
| Join approval by numeric ID only | `_handle_join_request()` validates `membership.telegram_user_id == telegram_user_id` |
| Forwarded links rejected | Invite link bound to specific Telegram numeric ID; other identities declined |
| Link revoked after use | `revoke_chat_invite_link()` called after successful approval |
| Per-account chat linking | `telegram_links` table scoped by `user_id`; deliveries only to linked chats |

---

## PHASE 5 — Webhook vs Polling

### 5.1 What the code supports

| Mode | Code path | When it runs | Production recommendation |
|---|---|---|---|
| **Webhook** | `POST /api/telegram/webhook` (route handler) | Telegram pushes updates to your backend via HTTPS | ✅ **Production** (Render) |
| **Polling** | `telegram_poll_job` in `backend/app/workers/scheduler.py` | Every 30s, calls `getUpdates` | Local development only |

### 5.2 Webhook configuration (production)

| Step | Action |
|---|---|
| 1 | Deploy backend to Render with `TELEGRAM_BOT_TOKEN`, `TELEGRAM_WEBHOOK_SECRET`, `TELEGRAM_MODE=webhook` |
| 2 | Call `POST /api/telegram/webhook/set` with body `{"url": "https://<your-render-backend>/api/telegram/webhook"}` |
| 3 | Telegram calls `setWebhook` with `secret_token=<TELEGRAM_WEBHOOK_SECRET>` |
| 4 | Verify: `GET /api/telegram/webhook/info` → `configured: true` |
| 5 | Verify: `GET /api/telegram/setup-status` → `webhook.configured: true` |

**Webhook URL format:** `https://<your-render-backend>.onrender.com/api/telegram/webhook`

**Secret token:** The value of `TELEGRAM_WEBHOOK_SECRET`. Telegram sends it as the `X-Telegram-Bot-Api-Secret-Token` header on every webhook request.

### 5.3 Inspecting webhook errors

| Check | Endpoint | What to look for |
|---|---|---|
| Webhook configured | `GET /api/telegram/webhook/info` | `configured: true`, `url_host` correct |
| Pending updates | `GET /api/telegram/webhook/info` | `pending_update_count` — if high, webhook may not be delivering |
| Last error | `GET /api/telegram/webhook/info` | `last_error_message` — if present, Telegram is having trouble reaching your backend |
| Webhook set audit | Audit logs | `telegram.webhook.set` action |

### 5.4 Testing incoming updates

1. Set webhook.
2. Send `/start` to your bot in a private Telegram chat.
3. Check Render backend logs for webhook processing (no secrets logged).
4. Bot should reply with welcome/linking instructions.

### 5.5 Polling (local dev only)

| Item | Detail |
|---|---|
| How it starts | `telegram_poll_job` runs every 30s via APScheduler when `TELEGRAM_MODE=polling` |
| Runs automatically on Render? | No — Render uses `TELEGRAM_MODE=webhook`. Polling is skipped if mode is not polling. |
| Separate worker required? | No, it runs in the scheduler process if enabled. |
| Prevent multiple instances | Singleton DB lease in scheduler prevents duplicate scheduler processes. |

**Do not configure both webhook and polling simultaneously.** The code does not support this architecture for production.

---

## PHASE 6 — Render Deployment Instructions

### 6.1 Which service needs Telegram environment variables

The **backend web service** on Render. All Telegram env vars go in the Render backend environment variables.

### 6.2 Web service vs worker

| Component | Handles | Runs on |
|---|---|---|
| Webhook receiver | `POST /api/telegram/webhook` | Backend web service (Render) |
| Delivery dispatch | `telegram_dispatch_job` | Backend web service (scheduler, `--workers 1`) |
| Group delivery | `process_group_pending` | Backend web service (scheduler) |
| Market scan | `telegram_market_scan_job` | Backend web service (scheduler) |
| Briefings | `telegram_briefings_job` | Backend web service (scheduler) |

**No separate worker is required.** The scheduler runs inside the backend process. Render start command:
```
alembic upgrade head && python -m app.cli seed && uvicorn app.main:app --host 0.0.0.0 --port $PORT --workers 1
```

### 6.3 Scheduler settings

The scheduler is enabled via `SCHEDULER_ENABLED=true` (default: `false`). If you want Telegram deliveries and group notifications to be sent automatically, you need the scheduler running.

| Variable | Purpose | Default |
|---|---|---|
| `SCHEDULER_ENABLED` | Enable APScheduler background jobs | `false` |
| `SCHEDULER_LEASE_SECONDS` | Singleton lease duration | `300` |

If `SCHEDULER_ENABLED=false`, Telegram deliveries are only sent when triggered manually (e.g. test endpoint) or when the scheduler is started separately.

### 6.4 Redeployment

A redeployment is necessary after:
- Changing any `TELEGRAM_*` environment variable
- Changing any SMTP environment variable
- Deploying new code

### 6.5 Verify the deployed bot is connected

| Check | Endpoint | Expected |
|---|---|---|
| Bot reachable | `GET /api/telegram/setup-status` | `telegram_api.reachable: true` |
| Webhook configured | `GET /api/telegram/setup-status` | `webhook.configured: true` |
| Group configured | `GET /api/telegram/setup-status` | (check `TELEGRAM_GROUP_CHAT_ID` is set) |
| Scheduler running | `GET /api/telegram/setup-status` | `worker.running: true` (if `SCHEDULER_ENABLED=true`) |
| Telegram jobs | `GET /api/telegram/setup-status` | `telegram_dispatch`, `telegram_market_scan`, `telegram_briefings` listed |

### 6.6 Inspect logs without leaking secrets

- Render dashboard → your backend service → Logs
- The code scrubs tokens from all log messages (`sanitize_log_text`)
- Never search logs for `TELEGRAM_BOT_TOKEN` or `TELEGRAM_WEBHOOK_SECRET`
- Look for: `telegram.dispatch`, `telegram.group_`, `telegram.invite_`, `telegram.join_`, `Telegram API error`

### 6.7 Test message delivery

| Test | Endpoint | Expected |
|---|---|---|
| Test notification | `POST /api/telegram/test` (authenticated) | `queued: true`, detail contains "sent" or "queued" |
| Admin overview | `GET /api/telegram/admin/overview` (admin only) | Bot reachable, group configured, delivery counts |

### 6.8 Identify errors

| Error type | Where to look |
|---|---|
| Webhook errors | `GET /api/telegram/webhook/info` → `last_error_message` |
| Permission errors | Render logs → `Telegram API error` messages |
| Database errors | Render logs → SQLAlchemy exceptions |
| API errors | Render logs → `telegram_webhook_handler failed` |
| Delivery failures | `GET /api/telegram/deliveries?status=failed` |

---

## PHASE 7 — End-to-End Testing Checklist

Tests marked **VERIFIED** are confirmed by code inspection. Tests marked **ME** require you to perform them (I cannot execute them without access to your Telegram bot, group, or Render deployment).

| # | Test | Action | Expected result | Status |
|---|---|---|---|---|
| 1 | Bot responds to `/start` | Send `/start` to bot in private chat | Welcome + linking instructions | ME |
| 2 | Bot responds to `/help` | Send `/help` to bot | Lists 14 commands | VERIFIED (code implements all) |
| 3 | Generate linking code | Frontend → Telegram → "Generate linking code" | Code displayed, expires in 10 min | VERIFIED (endpoint exists) |
| 4 | Link chat | Send `/link CODE` to bot | Bot confirms linked | ME |
| 5 | Group registration | Verify `TELEGRAM_GROUP_CHAT_ID` set in Render | `setup-status` → `group_configured: true` | ME |
| 6 | Group authorization | Verify bot is admin in Telegram group | Bot listed as admin with manage chat | ME |
| 7 | Bot can post test message | Frontend → Telegram → "Send test message" | Test message in linked chat | ME |
| 8 | Incoming group updates | Click invitation link in Telegram | Join request approved/declined based on verification | ME |
| 9 | Notifications reach group | Trigger community-safe notification | Message appears in group | ME |
| 10 | Duplicate suppression | Trigger same notification twice | Only one delivery (dedup) | VERIFIED (code implements dedup_key) |
| 11 | Severity filtering | Set `minimum_priority=HIGH`, trigger LOW alert | LOW alert suppressed for that user | VERIFIED (code implements priority_rank) |
| 12 | Digests work | Set `digest_frequency=daily`, wait for digest time | Digest message delivered | VERIFIED (code implements `run_briefings`) |
| 13 | Unauthorized groups rejected | Forward invite link to different Telegram account | Join request declined | VERIFIED (code validates numeric ID) |
| 14 | Telegram API failure handling | Bot API temporarily unavailable | Delivery marked deferred/failed, not joined | VERIFIED (code handles TelegramError) |
| 15 | Render restart | Restart Render service | Webhook still configured, deliveries resume | ME |
| 16 | Database persistence | Check `telegram_deliveries` / `telegram_group_deliveries` tables | Rows present with status | ME |

---

## PHASE 8 — Troubleshooting

| Problem | Diagnostic steps | Likely cause | Fix |
|---|---|---|---|
| **Bot token invalid** | Call `GET /api/telegram/setup-status` → `telegram_api.reachable` should be `true`. If `false`, check detail. | Wrong token, token revoked, or extra whitespace | Copy token fresh from @BotFather (`/token`), update `TELEGRAM_BOT_TOKEN`, redeploy |
| **Bot cannot send messages** | `POST /api/telegram/test` → check result. Check Render logs for `Telegram API error`. | Bot not admin in group, wrong chat ID, network issue | Verify bot is admin, verify `TELEGRAM_GROUP_CHAT_ID`, check Render outbound HTTPS |
| **Bot cannot read group messages** | Send `/start` in private chat — if it works, bot receives private messages. For group, join requests should be processed. | Privacy mode (doesn't affect join requests), bot not admin | Leave privacy mode enabled (join requests work regardless). Ensure bot is admin. |
| **Wrong group ID** | `GET /api/telegram/setup-status` → `group_configured` is true but no group deliveries. | `TELEGRAM_GROUP_CHAT_ID` has wrong value or missing minus sign | Obtain correct supergroup ID (negative, e.g. `-1001234567890`), update env, redeploy |
| **Bot added but not authorized** | Check Telegram group → Administrators → bot should be listed | Bot is a member but not an administrator | Promote bot to administrator with "manage chat" permission |
| **Webhook not receiving updates** | `GET /api/telegram/webhook/info` → `configured: false` or `last_error_message` present | Webhook URL wrong, secret mismatch, backend unreachable | Call `POST /api/telegram/webhook/set` with correct HTTPS URL, verify `TELEGRAM_WEBHOOK_SECRET` matches |
| **Polling conflicts** | Two scheduler processes running | `SCHEDULER_ENABLED=true` on multiple Render instances | Singleton DB lease prevents this. Ensure only one backend worker (`--workers 1`) |
| **Telegram rate limits** | Render logs → `Telegram rate limit (429)` | Too many messages in short time | Backoff is automatic (`retry_after`). Reduce notification frequency. |
| **Messages not being delivered** | `GET /api/telegram/deliveries?status=failed` → check `last_error` | Chat unlinked, bot not configured, quiet hours, priority filter | Link chat, configure bot, adjust preferences, check `minimum_priority` |
| **Render service restarting** | Render dashboard → service health | Build failure, missing env vars | Check Render logs, ensure all required env vars set |
| **Missing environment variables** | `GET /api/telegram/setup-status` → `telegram_api.reachable: false` | `TELEGRAM_BOT_TOKEN` not set | Add `TELEGRAM_BOT_TOKEN` in Render env, redeploy |
| **Database errors** | Render logs → SQLAlchemy errors | `DATABASE_URL` wrong, migrations not applied | Run `alembic upgrade head`, verify `DATABASE_URL` |
| **Duplicate notifications** | Check `telegram_deliveries` table for duplicate `dedup_key` | Producer re-enqueuing same dedup_key | Code handles idempotency (returns existing row). Verify producer logic. |

---

## PHASE 9 — Final Deliverables

### WHAT I NEED TO DO — IN ORDER

| # | Action | Label | Details |
|---|---|---|---|
| 1 | Open @BotFather in Telegram | ME | Search `@BotFather`, click Start |
| 2 | Create bot via `/newbot` | ME | Choose name and username (must end in `bot`) |
| 3 | Copy bot token from BotFather | ME | Token shown once — save securely, never paste in chat |
| 4 | Configure bot description/about | ME | BotFather → Edit Bot → Edit Description/About |
| 5 | Configure bot commands (optional) | ME | BotFather → Edit Bot → Edit Commands |
| 6 | Decide privacy mode | ME | Leave enabled (default) — join requests work regardless |
| 7 | Create/select your Telegram group | ME | The group where notifications will be delivered |
| 8 | Add bot to group | ME | Group Info → Add Members → search bot username |
| 9 | Make bot administrator | ME | Group Info → Administrators → add bot with "manage chat" |
| 10 | Get group chat ID | ME | Forward a group message to @userinfobot or similar; note negative ID (e.g. `-1001234567890`) |
| 11 | Set up SMTP email | ME | Obtain SMTP host/port/user/password/from from your email provider |
| 12 | Set `TELEGRAM_BOT_TOKEN` in Render | RENDER | Backend → Environment → add token |
| 13 | Set `TELEGRAM_BOT_USERNAME` in Render | RENDER | Backend → Environment → add username |
| 14 | Set `TELEGRAM_GROUP_CHAT_ID` in Render | RENDER | Backend → Environment → add negative group ID |
| 15 | Set `TELEGRAM_WEBHOOK_SECRET` in Render | RENDER | Generate random string, add to env |
| 16 | Set `TELEGRAM_VERIFICATION_SECRET` in Render | RENDER | Generate random string (optional, recommended) |
| 17 | Set SMTP vars in Render | RENDER | `SMTP_HOST`, `SMTP_PORT`, `SMTP_USER`, `SMTP_PASSWORD`, `SMTP_FROM`, `SMTP_USE_TLS` |
| 18 | Set `SCHEDULER_ENABLED=true` in Render | RENDER | Enable background jobs for automatic delivery |
| 19 | Redeploy backend | RENDER | Trigger new deploy on Render |
| 20 | Set webhook via API | ME | Call `POST /api/telegram/webhook/set` with `{"url": "https://<your-backend>/api/telegram/webhook"}` |
| 21 | Verify webhook | VERIFIED | `GET /api/telegram/webhook/info` → `configured: true` |
| 22 | Verify bot reachable | VERIFIED | `GET /api/telegram/setup-status` → `telegram_api.reachable: true` |
| 23 | Log in as `patelhet.0507@gmail.com` | ME | Platform owner account |
| 24 | Generate verification code | ME | Frontend → Telegram → "Connect Telegram" |
| 25 | Send code to bot in Telegram | ME | Send code privately to your bot |
| 26 | Check email for invitation | ME | Inbox should have "Your MarketPulseAI Telegram Group Invitation" |
| 27 | Open invitation link in Telegram | ME | Click with same verified Telegram account |
| 28 | Verify group membership | ME | Frontend → Telegram page → `membership_status: "joined"` |
| 29 | Send test notification | ME | Frontend → Telegram → "Send test message" |
| 30 | Verify group notification | ME | Community-safe notification should appear in group |

### Final go-live checklist

- [ ] Bot created via @BotFather, token saved securely
- [ ] Bot added to group as administrator with "manage chat"
- [ ] Group chat ID obtained (negative supergroup ID)
- [ ] `TELEGRAM_BOT_TOKEN` set in Render backend env
- [ ] `TELEGRAM_BOT_USERNAME` set in Render backend env
- [ ] `TELEGRAM_GROUP_CHAT_ID` set in Render backend env
- [ ] `TELEGRAM_WEBHOOK_SECRET` set in Render backend env
- [ ] SMTP configured for invitation email delivery
- [ ] `SCHEDULER_ENABLED=true` set in Render backend env
- [ ] Backend redeployed with new env vars
- [ ] Webhook set via `POST /api/telegram/webhook/set`
- [ ] Webhook info shows `configured: true`
- [ ] Bot reachable via `GET /api/telegram/setup-status`
- [ ] Verification code flow tested (code → bot → email → invite link → join)
- [ ] Test notification delivered to linked chat
- [ ] Group notification delivered to private group

### The very first action you should perform

**Open Telegram and start a chat with @BotFather.** This is step 1 — everything else (token, bot username, webhook, group setup, Render configuration) depends on having a bot token first.

---

### Document location

`docs/TELEGRAM_GROUP_SETUP_GUIDE.md`

**No application code was modified, no environment variables were changed, no Telegram API calls were made, no messages were sent to any Telegram group, and no secrets are exposed in this document.**
