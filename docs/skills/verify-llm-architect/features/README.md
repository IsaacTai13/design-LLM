# Features

- [Chat through the gateway with the mock model](chat-gateway.md) — `POST /v1/chat` JSON and SSE, `/debug/*` (proven 2026-12-16 at 7b9c11f839f6)

- [API key check and per-request limits](api-keys-and-limits.md) — `X-API-Key`, 401 and 400 rejections (draft)

- [Per-key token quota](per-key-quota.md) — 429 when one key uses up its tokens for the minute (draft)

- [Slot and queue limit](queue-limit.md) — 503 when every slot is busy and the queue is full or the wait runs out (draft)

- [Model too slow (504 timeout) versus model broken (502 upstream)](upstream-errors.md) — timeout before the first token, every other model failure 502, never 503 (draft)

- [Client hang-up frees the slot and unused quota](disconnect-release.md) — disconnect mid-answer cancels the model request; reply formats (draft)

- [Whole stack with docker compose](compose-stack.md) — gateway + conversation + db, one read-only key file (proven 2026-12-16 at 7b9c11f839f6)

- [Load-test keys, throughput measurement and runbook](load-test-keys.md) — `keys.csv` from `LOAD_TEST_API_KEYS` or the key file, `X-API-Key` in Artillery and `MEASURE_API_KEY` (draft)

- [Open load test (no X-API-Key)](open-loadtest.md) — `OPEN_LOADTEST` serves a request without the header as `open-loadtest`; wrong keys stay 401 (draft)

- [Cloud deploy configuration (synth only)](cloud-deploy-config.md) — secret `design-llm/api-keys` as `API_KEYS_JSON`, capacity variables, conversation service and Postgres in the stack; no deploy by agent-loop (draft)

## Not available

- Running on AWS and load tests against the ALB: by hand, from `docs/RUNBOOK.md` section 7; nothing here deploys.
