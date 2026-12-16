# Features

- [Chat through the gateway with the mock model](chat-gateway.md) — `POST /v1/chat` JSON and SSE, `/debug/*` (proven 2026-12-15 at 3c8a122bee52)

- [API key check and per-request limits](api-keys-and-limits.md) — `X-API-Key`, 401 and 400 rejections (proven 2026-12-15 at 3c8a122bee52)

- [Per-key token quota](per-key-quota.md) — 429 when one key uses up its tokens for the minute (draft)

- [Slot and queue limit](queue-limit.md) — 503 when every slot is busy and the queue is full or the wait runs out (proven 2026-12-15 at 3c8a122bee52)

## Not available

- Cancelling the model request when a client hangs up mid-answer (a later feature).
