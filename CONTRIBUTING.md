# Contributing

This is a personal research project, but it is structured so others can run and
understand it. Keep changes small, tested and honest about data.

## Setup

```bash
# backend
cd backend
pip install -r requirements.txt
alembic upgrade head
python -m app.cli seed --demo
uvicorn app.main:app --reload

# frontend
cd frontend
npm install
npm run dev
```

## Before opening a pull request

1. Run the backend tests: `cd backend && python -m pytest -q`
2. Run the frontend checks: `cd frontend && npm run typecheck && npm test && npm run build`
3. Do not run notebooks or train ML models on a low-power laptop; use Colab.
4. Update documentation when behavior or configuration changes.

## Rules

- **Never commit secrets** (`.env`, API keys, service accounts, tokens).
- **No fabricated data or results.** Missing data is reported as missing; it is
  never replaced with synthetic values outside the clearly-labelled demo mode.
- Delayed data is never called real-time.
- Probabilities are not calibrated unless a verified calibration artifact exists.
- A high directional accuracy is not profitability.
- Keep provider adapters independent and declare their capabilities honestly.
- Preserve immutable records: predictions and outcomes are append-only; fixes
  create new records or lifecycle bookkeeping, not rewrites.
- No automated trading or brokerage integration will be accepted.
- Use typed interfaces (Pydantic / TypeScript) and handle loading, error and
  empty states.

## Style

- Python: existing module layout, type hints, 4-space indentation.
- TypeScript: existing components and naming, no new UI framework.
- Migration required for schema changes; PostgreSQL and SQLite must both work.

## Data and licences

Do not add a model or dataset without recording its licence. See
[`docs/DATA_SOURCES_AND_QUOTAS.md`](docs/DATA_SOURCES_AND_QUOTAS.md).
