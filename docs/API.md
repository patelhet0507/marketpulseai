# REST API

Base URL: `{host}/api` · Interactive docs: `/docs` (OpenAPI at `/openapi.json`).

## Authentication

| Method | Credential | Used by |
|---|---|---|
| User session | `Authorization: Bearer <access JWT>` or `mp_access` HttpOnly cookie + `X-CSRF-Token` on unsafe methods | All dashboard endpoints; permissions from role (`OWNER`/`ADMIN`/`RESEARCHER`/`VIEWER`) |
| Legacy app key | `X-API-Key: <API_KEY>` or hashed `mpk_...` personal key | Preserves single-user access and scoped programmatic clients |
| Research worker | `Authorization: Bearer <hashed worker token>` | `/ml/jobs/next`, `/ml/jobs/{id}/result`, `/ml/heartbeat`, `/ml/models/register`, `/ml/experiments` (POST/PATCH) |

In development with authentication unconfigured, dashboard endpoints fall back
to local anonymous OWNER access (explicitly logged). In production an
unconfigured `AUTH_SECRET_KEY` fails closed. Access tokens are signed JWTs with
issuer, audience, expiration and session ID; refresh tokens are single-use
hashed JWTs with family reuse detection, stored in HttpOnly cookies.

Experiment tokens are created hashed and shown once; never expose them to the
frontend:

```bash
python -m app.cli create-token --name colab --scopes ml:read,ml:write
```

### Auth endpoints

| Method | Path | Auth | Description |
|---|---|---|---|
| GET | `/auth/config` | none | Public login/registration/password policy configuration |
| POST | `/auth/login` | none | Password login; sets HttpOnly cookies, returns short-lived access token + CSRF token |
| POST | `/auth/register` | none | VIEWER registration (enabled by default via `REGISTRATION_ENABLED=true`) |
| POST | `/auth/refresh` | refresh cookie | Rotates single-use refresh token; revokes family on reuse |
| POST | `/auth/logout` | user | Revokes session and clears cookies |
| GET | `/auth/me` | user | Current user, role and effective permissions (never password hash) |
| PATCH | `/auth/me` | user | Update display name |
| POST | `/auth/change-password` | user | Verify current password, rehash, revoke all sessions |
| GET/PUT | `/auth/email-notifications` | user | Per-event email toggles (`login`, `registration`, `api_key_created`, `api_key_rotated`, `api_key_revoked`, `password_changed`, `password_reset_requested`, `password_reset_completed`) + extra notifier emails; activity emails sent via SMTP when configured (registration also emails a new unique personal API key) |
| POST | `/auth/password-reset/request` | none | Generic 202; no account-existence disclosure |
| POST | `/auth/password-reset/confirm` | none | Consume one-time reset token (requires `PASSWORD_RESET_ENABLED=true`) |
| GET/DELETE | `/auth/sessions`, `/auth/sessions/{id}` | user | List/revoke own sessions |
| GET/POST | `/auth/api-keys` | user (`api_keys:manage`) | List/create scoped personal API keys (one-time plaintext display) |
| POST/DELETE | `/auth/api-keys/{id}/rotate`, `/auth/api-keys/{id}` | user (`api_keys:manage`) | Rotate/revoke personal key |
| GET/POST/PATCH | `/auth/users`, `/auth/users/{id}` | `users:manage` | Admin user management (activation, deactivation, role changes with hierarchy guard) |
| POST | `/auth/users/{id}/reset-token` | `users:manage` | One-time out-of-band recovery token |

## Health & overview

| Method | Path | Auth | Description |
|---|---|---|---|
| GET | `/health` | none | Liveness, DB check, version, demo flag |
| GET | `/health/stats` | none | Row counts |
| GET | `/overview` | app | Aggregated dashboard widget payload |

## Events & ingestion

| Method | Path | Auth | Description |
|---|---|---|---|
| GET | `/events` | app | Filters: `q`, `source_id`, `category`, `sentiment`, `country`, `instrument_id`, `since_hours`, `has_predictions`, `synthetic`, `order`, `limit`, `offset` |
| GET | `/events/categories` | app | Extensible taxonomy |
| GET | `/events/{id}` | app | Full event with predictions |
| GET | `/events/{id}/relationships` | app | Entity relationship graph |
| GET | `/events/{id}/cluster` | app | Story timeline: all clustered reports in publication order with per-report relation (primary/duplicate_coverage/update/correction/conflicting). See [`EVENT_INTELLIGENCE.md`](EVENT_INTELLIGENCE.md) |
| POST | `/events/{id}/predict` | app | Run models for an event; returns created/skipped/errors |
| POST | `/ingestion/run` | app | Collect from enabled sources now |
| GET | `/ingestion/jobs` | app | Recent ingestion jobs |

## Sources & connectors

| Method | Path | Auth | Description |
|---|---|---|---|
| GET | `/sources` | app | Source registry (never includes secrets) |
| GET | `/sources/catalog` | app | Connector capabilities + provider flags (booleans) |
| GET | `/sources/health` | app | Connector health dashboard |
| PATCH | `/sources/{id}` | app | Enable/disable, polling interval, config, reliability |
| GET | `/sources/{id}/runs` | app | Collection history |
| POST | `/sources/{id}/run` | app | Run one connector now |

## Markets & instruments

| Method | Path | Auth | Description |
|---|---|---|---|
| GET | `/exchanges` | app | Exchange capability registry |
| GET | `/instruments` | app | Search/filter instrument universe |
| GET | `/instruments/{id}` | app | Instrument reference data |
| GET | `/instruments/{id}/prices` | app | Stored OHLCV bars |
| GET | `/instruments/{id}/events` | app | Linked events |
| GET | `/instruments/{id}/predictions` | app | Predictions for the instrument |
| GET | `/instruments/{id}/intelligence` | app | Composite stock page payload |
| GET | `/markets/indices` | app | Index snapshot from stored bars |

## Predictions & accuracy

| Method | Path | Auth | Description |
|---|---|---|---|
| GET | `/predictions` | app | Filters: event, instrument, model, horizon, direction, impact, status |
| GET | `/predictions/{id}` | app | Single immutable prediction |
| POST | `/predictions/{id}/evaluate` | app | Compute and store outcome (synthetic refused by default) |
| POST | `/predictions/{id}/invalidate` | app | Terminal INVALIDATED with a required reason; original preserved |
| POST | `/predictions/evaluate-pending` | app | Batch evaluation of matured predictions |
| POST | `/predictions/maturity/run` | app | Trading-session maturity engine (idempotent) |
| GET | `/predictions/lifecycle/summary` | app | Counts per lifecycle state |
| GET | `/accuracy/summary` | app | Legacy leaderboard + breakdowns + disclaimer |
| GET | `/accuracy/leaderboard` | app | Legacy model leaderboard |
| GET | `/research/lifecycle` | app | Lifecycle overview for the research dashboard |
| GET | `/research/evaluation` | app | Full evaluation report (statuses, horizons, markets, sectors, calibration, coverage) |
| GET | `/research/model-comparison?horizon=3` | app | Disclosure-first comparison with common-key metrics and reference baselines |

## Backtesting

| Method | Path | Auth | Description |
|---|---|---|---|
| POST | `/backtests` | app | Chronological 70/15/15 backtest with embargo |
| GET | `/backtests` | app | Persisted runs |
| GET | `/backtests/{run_id}` | app | Stored parameters and metrics |

## Research / Colab

| Method | Path | Auth | Description |
|---|---|---|---|
| POST | `/ml/jobs` | app | Queue a job (`inference`, `training`, `backtest`, `evaluation`) |
| GET | `/ml/jobs` | app | List jobs |
| GET | `/ml/jobs/next?worker_id=...&lease_seconds=...` | worker | Claim the next pending job (null when empty) |
| POST | `/ml/jobs/{id}/result` | worker | Submit validated predictions; idempotent by result hash |
| POST | `/ml/heartbeat` | worker | Worker presence + lease extension |
| GET | `/ml/status` | app | Colab connection panel payload |
| GET | `/ml/adapters` | app | Inference adapter availability |
| GET | `/ml/models` | app | Registered model versions |
| POST | `/ml/models/register` | worker | Register a model version |
| GET | `/ml/metrics` | app | Stored metrics (synthetic excluded) |
| POST | `/ml/experiments` | worker | Create experiment run |
| GET | `/ml/experiments` | app | List experiments (paginated, optional status) |
| GET | `/ml/experiments/{id}` | app | Experiment details |
| GET | `/ml/experiments/compare?ids=a&ids=b` | app | Read-only comparison with differing fields |
| PATCH | `/ml/experiments/{id}` | worker | Update metrics/status |

## User state (all scoped to the authenticated user)

| Method | Path | Auth | Description |
|---|---|---|---|
| GET/POST | `/watchlists` | app | List / create |
| PATCH/DELETE | `/watchlists/{id}` | app | Update / delete |
| POST | `/watchlists/{id}/items` | app | Add instrument |
| DELETE | `/watchlists/{id}/items/{item_id}` | app | Remove |
| GET | `/notifications` | app | History (including suppressed) |
| POST | `/notifications/{id}/read` | app | Mark read |
| POST | `/notifications/read-all` | app | Mark all read |
| GET/PUT | `/notifications/preferences` | app | Thresholds, quiet hours, push toggle |
| POST | `/notifications/dispatch-pending` | app | Retry pending FCM pushes |
| GET | `/settings` | app | Stored preferences |
| GET | `/settings/public` | app | Safe runtime flags |
| PUT | `/settings/{key}` | app | Update allowed keys (`notifications`, `push_tokens`, `ui`, `research`) |
| POST/DELETE | `/settings/push-tokens` | app | Register / remove FCM device token |
| GET/POST/DELETE | `/research/saved`, `/research/saved/{id}` | user | Private saved research bookmarks |
| GET | `/audit` | `audit:read` (OWNER/ADMIN) | Structured audit trail with outcome and correlation ID |

## Example

```bash
curl -s http://localhost:8000/api/events?limit=3 -H "X-API-Key: $API_KEY"
curl -s -X POST http://localhost:8000/api/ingestion/run \
  -H "X-API-Key: $API_KEY" -H "Content-Type: application/json" \
  -d '{"source_keys":["et-markets-rss"],"since_hours":24,"max_documents_per_source":10}'
curl -s "http://localhost:8000/api/ml/jobs/next?worker_id=colab-1" \
  -H "Authorization: Bearer $EXPERIMENT_TOKEN"
```

## Error format

Domain errors:

```json
{ "error": "connector_unavailable", "detail": "NSE announcements require an authorized endpoint", "context": {"source": "nse-announcements"} }
```

Validation errors use FastAPI's standard `422` array; the frontend renders the
messages. No stack traces or secrets are returned.
