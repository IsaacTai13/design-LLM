# Features

- [Chat through the gateway with the mock model](chat-gateway.md) — `POST /v1/chat` JSON and SSE, `/debug/*` (proven 2026-12-15 at 0cc212d5c43a)

## Not available

- API key check (401 invalid_api_key), input/output limits (400 context_overflow), per-key quota (429 rate_limited), queue limit (503 overloaded): later features.
