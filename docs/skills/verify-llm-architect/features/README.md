# Features

- [Chat through the gateway with the mock model](chat-gateway.md) — `POST /v1/chat` JSON and SSE, `/debug/*` (proven 2026-12-15 at 28e6d076f623)

- [API key check and per-request limits](api-keys-and-limits.md) — `X-API-Key`, 401 and 400 rejections (proven 2026-12-15 at 28e6d076f623)

- [Per-key token quota](per-key-quota.md) — 429 when one key uses up its tokens for the minute (proven 2026-12-15 at 28e6d076f623)

## Not available

- Queue limit (503 overloaded): a later feature.
