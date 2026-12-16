# 0002 API key check and per-request limits inside the teacher's gateway

## Status
Accepted

## Context
The teacher's gateway served every request: no API key, `max_tokens` only `>= 1`, no input
limit. Shared-Specification.md requires the key in the `X-API-Key` header only, 401
`invalid_api_key` for a bad key, and 400 `context_overflow` for `max_tokens` outside 1–256 or
input over 1,536 tokens. Later features (quota, queue) need to know who is calling, and tests
must be able to swap the token counter and the rate limiter without a real model.

## Decision
- Everything stays in `services/gateway/main.py` (see `docs/ARCHITECTURE.md`). New parts:
  `Settings`/`load_settings()` (the gateway's own env vars), `KeyStore` (loads the JSON file
  named by `API_KEYS_FILE` once; raw keys never leave it), `ApiKeyIdentity` (`user`,
  `key_id` = first 12 hex chars of sha256(key), `tokens_per_minute`), `ErrorCode` +
  `error_response()`, token counters, and `GatewayState` built by `build_state()` and kept on
  `app.state.gw`. The state is built at import so tests and uvicorn see the same object.
- `chat()` checks in a fixed order: key → `max_tokens` → `count_tokens` → `RateLimiter.check(req,
  identity, input_tokens)`. `max_tokens` has no pydantic `ge/le`, so a bad value is 400, not 422.
- Default counter `estimate_tokens`: CJK (incl. kana, hangul) 1 per character, other characters
  ceil(n/3), +4 per message. `TOKEN_COUNTER=llama` asks the upstream `/tokenize` instead.
- No `API_KEYS_FILE` means an empty key table (every request 401) plus a startup log line; a
  malformed file stops startup.
- `api_keys.example.json` (placeholder keys, one load-test key with 60,000 tokens/minute) is
  committed; `api_keys.json` is git-ignored.

```mermaid
flowchart LR
  H[X-API-Key] -->|unknown/revoked| E401[401 invalid_api_key]
  H --> M{max_tokens 1..256}
  M -->|no| E400[400 context_overflow]
  M --> C{count_tokens <= 1536}
  C -->|no| E400
  C --> L[RateLimiter.check] --> U[upstream]
```

## Alternatives
- FastAPI dependency / middleware for the key: hides the fixed order the plan's tests check.
- Keep pydantic `le=256`: gives 422 with FastAPI's body, not the specified 400.
- Always use `/tokenize`: adds an upstream call per request and needs the model in tests.

## Consequences
- The estimate can differ from the real tokenizer; the optional calibration decides later
  whether the 1,536 limit should move.
- The teacher's other env vars are still read at import; only the new ones go through
  `load_settings()`.
- The key file is read once; editing it needs a restart.
