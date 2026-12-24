# Google Colab research bridge

Colab is a research worker, not a production dependency. If it disconnects, the
FastAPI app keeps serving and the local baseline keeps predicting.

## 1. Credentials

Two different credentials exist and must not be confused:

| Credential | Header | Used for |
|---|---|---|
| Application API key | `X-API-Key` | Reading events, instruments and prices from notebooks |
| Experiment token | `Authorization: Bearer` | Claiming jobs, submitting results, heartbeats, registering models/experiments |

Create a scoped experiment token on the backend host:

```bash
cd backend
python -m app.cli create-token --name colab --scopes ml:read,ml:write
# prints the token exactly once; only its HMAC hash is stored
```

Store both in **Colab Secrets** (the key icon in the left panel), never in a
cell or output:

- `MARKETPULSE_TOKEN` - experiment token
- `MARKETPULSE_API_KEY` - application key (read endpoints)
- `MARKETPULSE_API_URL` - e.g. `https://your-backend.example.com/api`

The frontend never receives the experiment token.

## 2. Backend reachability

Colab must reach the FastAPI URL. For local development this needs a public
tunnel (ngrok/cloudflared) or a deployed backend. The notebook does not assume
the backend is reachable: every request has a timeout and an explicit error.

## 3. Notebooks

| Notebook | Purpose | Needs |
|---|---|---|
| `00_environment_and_connectivity` | env check, heartbeat, claim/submit exchange test, experiment record | worker token |
| `01_historical_data_collection` | pull events/instruments/prices, save raw with timestamps | app key (or sample data) |
| `02_dataset_preparation` | clean, dedupe, map tickers, labels, chronological split | sample data fallback |
| `03_baseline_models` | majority, lexicon, logistic regression, random forest | sklearn |
| `04_finbert_deberta_experiments` | FinBERT comparison, guarded DeBERTa fine-tune | transformers/torch (+GPU for fine-tune) |
| `05_qwen_experiments` | structured extraction with Qwen2.5-1.5B-Instruct | transformers/torch |
| `06_xgboost_market_prediction` | text + market features, 1/3/5-day models | xgboost, sklearn |
| `07_ensemble_comparison` | calibration on validation, ensemble strategies | sklearn |
| `08_historical_backtesting` | leakage-safe chronological simulation | app key or sample data |
| `09_live_shadow_testing` | claim real jobs, predict, submit, heartbeat | worker token |
| `10_final_research_report` | aggregate metrics, error analysis, limitations | outputs from 03-08 |

All notebooks run independently after their install cell. Results are written to
`outputs/` (or Google Drive `MyDrive/MarketPulseAI/outputs`). The bundled
`sample_data/` is **synthetic** and every notebook using it prints a warning.

Regenerate notebooks and sample data:

```bash
cd notebooks
python generate_notebooks.py
```

## 4. Job payload contract

Jobs are created from the dashboard (**Colab Connection → Queue test job**) or
the API (`POST /api/ml/jobs`). For inference jobs, the payload should contain:

```json
{
  "events": [
    {
      "event_id": "<uuid>",
      "instrument_id": "<uuid>",
      "ticker": "AAPL",
      "exchange": "NASDAQ",
      "company_name": "Apple Inc.",
      "headline": "Apple beats quarterly earnings expectations",
      "summary": "Permitted short summary...",
      "event_category": "earnings_surprise",
      "published_at": "2026-01-02T15:30:00Z",
      "evidence_quality": 0.8,
      "novelty": 0.7,
      "horizon_days": 3,
      "url": "https://example.com/item"
    }
  ],
  "connectivity_test": false
}
```

A job with `"connectivity_test": true` may be completed with zero predictions.
Normal inference jobs require at least one valid prediction to succeed.

Submission body (`POST /api/ml/jobs/{id}/result`):

```json
{
  "worker_id": "colab-shadow-ab12cd34",
  "model_name": "colab-lexicon-baseline",
  "model_version": "0.1",
  "metrics": {"eval_loss": 0.42},
  "predictions": [
    {
      "event_id": "<uuid>",
      "instrument_id": "<uuid>",
      "output": { "...": "AIPredictionOutput fields, validated server-side" }
    }
  ],
  "logs": "optional"
}
```

The server validates every output, overrides ticker/exchange/company identity,
rejects duplicate immutable predictions, ignores self-certified calibration and
returns per-item rejection reasons.

## 5. Reliability semantics

- **Lease:** a claimed job has a lease (default 15 min). Heartbeats can extend it.
- **Disconnect:** if the runtime dies, the lease expires and the job returns to
  `PENDING` with attempts preserved.
- **Idempotent replay:** resubmitting the exact same result returns
  `idempotent_replay: true`. A *different* result for a completed job is
  rejected with `409`.
- **No permanent dependency:** experiments queue while no worker is connected.

## 6. What could go wrong (and how it is handled)

| Failure | Behavior |
|---|---|
| Wrong/revoked token | `401`, notebook stops with a clear message |
| Backend unreachable | request exception with URL; retry/backoff, no fake output |
| Malformed model JSON | rejected per item; job fails if nothing valid |
| Runtime timeout mid-job | lease expiry requeues the job |
| Two workers claim | DB row lock (`FOR UPDATE SKIP LOCKED` on PostgreSQL) |

## 7. Privacy and content

Only permitted metadata/summaries flow to Colab. The experiment token grants
access to the job payload, not the whole database. Never paste proprietary
datasets or tokens into public notebook outputs.
