# Email Setup

## Implementation (actual)
- SMTP via Python `smtplib` (`backend/app/services/email.py`).
- Used for: password reset emails, Telegram group invitation emails, per-activity notification emails (when enabled/configured).
- Password reset token is single-use/expiring and emailed as background task; generic responses avoid account enumeration.

## Env vars
- `SMTP_HOST` - SMTP server host
- `SMTP_PORT` - 587 (STARTTLS) or 465 (SSL)
- `SMTP_USER` - SMTP username
- `SMTP_PASSWORD` - SMTP password/app password (secret)
- `SMTP_FROM` - verified sender email
- `SMTP_USE_TLS` - true for STARTTLS
- `FRONTEND_URL` - `https://your-frontend` (used for reset links)
- `PASSWORD_RESET_ENABLED=true`

## Provider options
- Gmail SMTP (app password), SendGrid SMTP, Mailgun SMTP, SES SMTP, Postmark SMTP etc. Use a provider that allows your sender.

## Test
1. Set SMTP vars on backend and redeploy.
2. Use forgot-password flow for a real account; confirm email arrives with reset link to `FRONTEND_URL/reset-password?token=...`.
3. Confirm Telegram invitation email arrives after verification (subject: "Your MarketPulseAI Telegram Group Invitation").
4. Check backend logs for `*_email_not_sent`/delivery failures (no secrets logged).

## Safety
- Do not mark email-delivered flows as success unless send succeeds.
- Keep SMTP credentials backend-only.
