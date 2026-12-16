# Features

- [Chat through the gateway with the mock model](chat-gateway.md) — `POST /v1/chat` JSON and SSE, `/debug/*` (proven 2026-12-16 at 250d140f3123)

- [API key check and per-request limits](api-keys-and-limits.md) — `X-API-Key`, 401 and 400 rejections (proven 2026-12-16 at ad197baf0cb2)

- [Per-key token quota](per-key-quota.md) — 429 when one key uses up its tokens for the minute (draft)

- [Slot and queue limit](queue-limit.md) — 503 when every slot is busy and the queue is full or the wait runs out (draft)

- [Client hang-up frees the slot and unused quota](disconnect-release.md) — disconnect mid-answer cancels the model request; reply formats (proven 2026-12-16 at 250d140f3123)

## Not available

- Running on AWS (`cdk deploy`) and load tests against the ALB (a separate session).
