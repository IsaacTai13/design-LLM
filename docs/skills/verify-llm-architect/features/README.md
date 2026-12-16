# Features

- [Chat through the gateway with the mock model](chat-gateway.md) — `POST /v1/chat` JSON and SSE, `/debug/*` (proven 2026-12-16 at c20e4833c373)

- [API key check and per-request limits](api-keys-and-limits.md) — `X-API-Key`, 401 and 400 rejections (proven 2026-12-16 at c20e4833c373)

- [Per-key token quota](per-key-quota.md) — 429 when one key uses up its tokens for the minute (draft)

- [Slot and queue limit](queue-limit.md) — 503 when every slot is busy and the queue is full or the wait runs out (proven 2026-12-16 at c20e4833c373)

- [Model too slow (504 timeout) versus model broken (502 upstream)](upstream-errors.md) — timeout before the first token, every other model failure 502, never 503 (draft)

- [Client hang-up frees the slot and unused quota](disconnect-release.md) — disconnect mid-answer cancels the model request; reply formats (draft)

- [Whole stack with docker compose](compose-stack.md) — gateway + conversation + db, one read-only key file (draft)

## Not available

- Running on AWS (`cdk deploy`) and load tests against the ALB (a separate session).
