# AI Providers / ML

## Actual state
- ML stack is primarily local/model-library based (FinBERT/Qwen names configured) with `ENABLE_TRANSFORMERS=false` by default.
- `FINBERT_MODEL_NAME`, `QWEN_MODEL_NAME`, `MODEL_CACHE_DIR`, `ENABLE_TRANSFORMERS` control model behavior.
- No OpenAI/Gemini/Groq cloud key is required by current code paths unless you add them; provider-credential storage supports per-user keys (e.g. OPENAI/GEMINI/GROQ/FINNHUB/ALPHA_VANTAGE) but do not assume cloud LLM calls are active.

## Per-user isolation
- Users' API credentials are stored encrypted per account (`provider_credentials`), masked in API responses, never cross-account.

## If enabling transformer/LLM features
- Ensure host has enough RAM/CPU/GPU as needed.
- Set `ENABLE_TRANSFORMERS=true` only when model/runtime deps are installed.
- Keep keys per-account where possible; platform defaults must not expose personal keys.
