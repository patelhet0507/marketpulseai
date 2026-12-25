# Telegram Setup (Central Bot + Private Group)

## Model (implemented)
- One central bot (platform). One private supergroup for verified MarketPulseAI users.
- User verifies identity by sending a one-time code to the bot (deep link or manual). Code: 5-min, single-use, rate-limited.
- After verification, backend creates a one-time Telegram invite link (`creates_join_request=true`, member limit 1, expires in 10 minutes) and emails it to the user's registered MarketPulseAI email. The link is never shown in API/chat.
- Bot approves join request only when Telegram numeric user ID matches the verified identity bound to that pending invitation and account is active. Others declined. Link revoked after successful approval; membership marked joined. Telegram API failures do not mark joined.
- Group receives community-safe notification priorities (CRITICAL/HIGH/MEDIUM/LOW) via dispatch; no private account data/credentials.

## Env vars (backend)
- `TELEGRAM_BOT_TOKEN` (BotFather token) - secret
- `TELEGRAM_BOT_USERNAME` (no @)
- `TELEGRAM_GROUP_CHAT_ID` (private supergroup id, usually `-100...`)
- `TELEGRAM_WEBHOOK_SECRET` (random secret; sent to Telegram `setWebhook` secret_token)
- `TELEGRAM_VERIFICATION_SECRET` (random pepper)
- `TELEGRAM_MODE=webhook` (prod)

## Manual setup
1. In Telegram, open @BotFather -> `/newbot` -> set name/username. Copy token.
2. Create a private Telegram group. Convert to supergroup if needed. Add the bot.
3. Make bot admin with only needed permissions: invite users via link / manage join requests, send messages. No need for full admin.
4. Get group chat id safely (e.g. via a controlled bot API call/logging in dev, or forwarding a message to a trusted ID bot) - store as `TELEGRAM_GROUP_CHAT_ID`.
5. Set backend env vars and deploy.
6. Register webhook (replace placeholders, do not paste real secrets into code):
   - `curl -X POST "https://api.telegram.org/bot<token>/setWebhook" -d "url=https://<backend>/api/telegram/webhook" -d "secret_token=<TELEGRAM_WEBHOOK_SECRET>"`
7. Test bot connectivity: `GET /api/telegram/status` (authenticated) and `POST /api/telegram/test` (after linking).
8. Test verification: generate code in Settings -> Telegram, send to bot, confirm email invite received.
9. Test join: open emailed link with verified Telegram account; confirm bot approves and revokes link.
10. Test rejection: forward link to a different Telegram account; confirm declined.
11. Test notification: trigger/send test notification and confirm group delivery (and no private data).

## Notes
- SMTP must work for invitation email delivery.
- Keep bot token/webhook secret backend-only.
- Re-requesting invite revokes previous pending link.
