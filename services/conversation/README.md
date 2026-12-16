# Conversation Service (Person A) - Design Claude

The model behind Person B's gateway has no memory. This service gives it one:

```
browser --(X-API-Key)--> conversation service --(same X-API-Key)--> B's gateway --> Qwen3.5-2B
                                |
                                +--> PostgreSQL (conversations, messages)
```

- **Isolation**: each API key maps to one user; every SQL query filters by that user.
  Someone else's conversation id returns 404, never its content.
- **Memory**: before each question we load earlier *complete* Q&A pairs and keep the
  newest ones that fit a 1,536-token budget (Shared-Specification section 3). The current
  question is never cut; if it alone is too long, the user is asked to shorten it.
- **Streaming**: the answer is relayed word by word (SSE). Stop closes the connection to B
  so the model slot is freed; the partial answer is saved as `incomplete`.
- **Failure handling**: every error code in spec section 4, "error then done" treated as
  failure, one automatic retry on `context_overflow` with half the history, idempotent
  retries via `client_msg_id`.

## Status in this repo

- Runs on its own for now: the `docker-compose.yml` **in this folder** starts only its
  PostgreSQL for local development and tests. The root `docker-compose.yml` is unchanged;
  wiring this service into it (and updating the skeleton tests) is item 5 in
  `docs/spec-sync/person-a-findings-2026-12-15.md`, waiting for Person B.
- Follows the spec as written: one key per user, forwarded to the gateway as `X-API-Key`.
  The two-layer key idea (item 1) is not built.
- Reads Person B's key file format (`API_KEYS_FILE`, the same file the gateway reads).
- These tests are not collected by the root `pytest`; run them from this folder.

## Files

| Path | What it does |
|---|---|
| `app/main.py` | Routes, and the streaming relay (`relay_answer`) |
| `app/auth.py` | API key -> user (reads B's key file, keeps only SHA-256 hashes in memory) |
| `app/repository.py` | All SQL; the isolation rule lives here |
| `app/context.py` | Chooses which history to send (token budget) |
| `app/gateway_client.py` | Calls B's `POST /v1/chat` and reads the stream |
| `app/static/index.html` | The single-page chat UI |
| `fake_gateway/main.py` | Stand-in for B with magic words for every failure |
| `tests/` | Tests: isolation, memory, errors, retries, key file |
| `eval/run_eval.py` | Experiment: full history vs. last-k turns |

## Startup (啟動)

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements-dev.txt
docker compose up -d db                       # PostgreSQL on port 5433
.venv/bin/python scripts/make_key.py alice bob > config/dev_keys.local.txt   # keys (git-ignored)
.venv/bin/pytest -q                           # all tests
.venv/bin/uvicorn fake_gateway.main:app --port 9000 &   # fake B
.venv/bin/uvicorn app.main:app --port 8001              # open http://127.0.0.1:8001
```

Use the real W12 gateway instead of the fake one: `GATEWAY_URL=http://127.0.0.1:8000`.

The container (`Dockerfile`, linux/amd64) listens on port **8001**.

## Health check (健康檢查)

`GET /health` returns `200 {"status": "ok"}`. It checks only this service, not the
gateway or the model, so a slow model never makes the load balancer restart us.

## Memory experiment

```bash
EVAL_API_KEY=<key> .venv/bin/python eval/run_eval.py --gateway http://127.0.0.1:9000
```

Prints success rate, recall of an early fact, estimated input tokens and TTFT per strategy,
and writes the raw rows to `eval/results/`.

## Environment variables (環境變數)

| Name | Default | Meaning |
|---|---|---|
| `GATEWAY_URL` | `http://127.0.0.1:9000` | Person B's gateway |
| `DATABASE_URL` | local docker Postgres | PostgreSQL connection |
| `API_KEYS_JSON` / `API_KEYS_FILE` | `config/api_keys.json` | Person B's key file: `{"<key>": {"user": ..., "revoked": ...}}` (git-ignored) |
| `MESSAGES_TOKEN_BUDGET` | `1536` | spec section 3 |
| `MAX_OUTPUT_TOKENS` | `256` | spec section 2 |
| `HISTORY_MAX_TURNS` | empty (no cap) | memory strategy |
