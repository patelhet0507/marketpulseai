# Optional AI Studio Node adapter

Google AI Studio Build mode can provide a React frontend and a Node.js server
runtime. Node cannot execute the Python FastAPI backend, so the backend stays a
separate deployment.

This adapter is a **thin proxy only**:

- forwards allowlisted `/api/*` dashboard requests,
- injects `X-API-Key` from the server environment,
- blocks Colab worker endpoints (`/ml/jobs/next`, `/result`, `/heartbeat`,
  `/models/register`) because those need an experiment bearer token that must
  never reach the frontend,
- applies CORS, body-size and timeout limits,
- contains no business logic, database access or AI inference.

## Run

```bash
cd adapters/ai-studio-node
node server.mjs
```

No npm dependencies are required (Node 18+).

## Environment

```
MARKETPULSE_API_URL=http://localhost:8000
MARKETPULSE_API_KEY=your-dashboard-api-key
ALLOWED_ORIGIN=http://localhost:5173
PORT=8787
```

In AI Studio, point the frontend's `VITE_API_BASE_URL` at the adapter origin
(for example `http://localhost:8787/api`). In production, prefer calling the
FastAPI backend directly over HTTPS and use this adapter only if the hosting
environment requires a Node server.

Never put the API key in frontend code or `VITE_*` variables.
