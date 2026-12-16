# Features

- [Chat through the gateway with the mock model](chat-gateway.md) — `POST /v1/chat` JSON and SSE, `/debug/*` (proven 2026-12-15 at 85f9254741a2)

- [API key check and per-request limits](api-keys-and-limits.md) — `X-API-Key`, 401 and 400 rejections (proven 2026-12-15 at 85f9254741a2)

## Not available

- Per-key quota (429 rate_limited) and queue limit (503 overloaded): later features.
