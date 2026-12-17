# Conversation Service (Person A) - Design Claude

The model behind Person B's gateway has no memory. This service gives it one:

```
browser --(X-API-Key)--> conversation service --(same X-API-Key)--> B's gateway --> Qwen3.5-2B
                                |
                                +--> PostgreSQL (conversations, messages)
```

- **Isolation**: each API key maps to one user; every SQL query filters by that user.
  Someone else's conversation id returns 404, never its content.
- **Memory**: before each question we load earlier *complete* Q&A pairs and choose what
  fits a 1,536-token budget (Shared-Specification section 3): the newest 2 pairs, then
  older pairs **relevant to the question** (BM25 keyword retrieval over the chat history,
  a small RAG step), then more recent pairs. The current question is never cut; if it
  alone is too long, the user is asked to shorten it.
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

## Design decisions (ADRs)

Short records of the important choices: the context, the options, what we picked, and what it costs.

| ADR | Decision |
|---|---|
| [0001](docs/adr/0001-keyword-retrieval-for-memory.md) | Keyword retrieval (BM25) for chat memory, not embeddings |
| [0002](docs/adr/0002-404-for-other-users-conversations.md) | Answer 404 (not 403) for another user's conversation |
| [0003](docs/adr/0003-postgresql-for-conversations.md) | PostgreSQL for conversations and messages |

Person B's gateway decisions are in the repo-level [`docs/adr/`](../../docs/adr/).

## Files

| Path | What it does |
|---|---|
| `app/main.py` | Routes, and the streaming relay (`relay_answer`) |
| `app/auth.py` | API key -> user (reads B's key file, keeps only SHA-256 hashes in memory) |
| `app/repository.py` | All SQL; the isolation rule lives here |
| `app/context.py` | Chooses which history to send (token budget, `recent` or `hybrid`) |
| `app/memory.py` | Scores older turns by relevance to the question (BM25) |
| `app/gateway_client.py` | Calls B's `POST /v1/chat` and reads the stream |
| `app/static/index.html` | The single-page chat UI |
| `fake_gateway/main.py` | Stand-in for B with magic words for every failure |
| `tests/` | Tests: isolation, memory, errors, retries, key file |
| `eval/run_eval.py` | Experiment: recent vs. hybrid vs. last-k turns, short and long chats |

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
EVAL_API_KEY=<key> .venv/bin/python eval/run_eval.py --long 30 --strategies recent,hybrid
```

Each case states a fact in turn 1, adds small talk, then asks about the fact. `--long 30`
adds 30 small-talk turns so the fact no longer fits in the budget. Prints success rate,
how often the fact was sent, recall, estimated input tokens and latency per strategy, and
writes the raw rows to `eval/results/`. Use `FAKE_DELAY_S=0` on the fake gateway for fast runs.

### Results on AWS (2026-12-16, deployed stack)

The deployed stack (Person B's gateway, llama-server on Fargate, 4 vCPU, 4 slots, CPU only),
`--long 30`, 10 keyword cases + 2 paraphrase cases, one run, requests sent one at a time.

| Strategy | Keyword questions: fact sent | Keyword questions: recall | Paraphrased: recall | Est. input tokens (p50) | TTFT p50 | Total p50 |
|---|---|---|---|---|---|---|
| `recent` | 0% | 0% | 0% | ~1,450 | 0.76 s | 5.95 s |
| `hybrid` | 100% | **100%** | 0% | ~1,480 | **19.8 s** | 20.2 s |

- **Recall holds in the cloud**: 0% -> 100% for keyword questions, same as on the laptop.
- **New cost found only on CPU: prompt caching.** llama-server reuses the work for a prompt
  whose beginning matches the previous one. `hybrid` puts the recalled old turn at the
  **start** of the history, so the beginning changes and the whole ~1,500-token prompt is
  processed again (~20 s on 4 vCPUs). Evidence: the one `hybrid` request that recalled
  nothing (`allergy-para`, so it sent the same messages as `recent`) had a TTFT of 0.23 s.
- **Caveat**: the eval reuses the same small talk in every case, which makes `recent` hit the
  cache unusually often (its first two requests, before the cache was warm, took ~20 s too).
  In a real chat that is over budget, `recent` also drops the oldest turn from the front on
  every question, which changes the beginning as well. So the real gap is smaller than this
  table shows; measuring it on real multi-turn chats is future work.
- Raw rows: `eval/results/` (git-ignored).

### Results on a laptop (2026-12-16, real model)

Teacher's W12 gateway + Qwen3.5-2B Q4_K_M on llama.cpp, on a MacBook (not AWS), 10 keyword
cases + 2 paraphrase cases, each run twice. "Recall" = the answer contains the fact.

| Chat length | Strategy | Keyword questions: recall | Paraphrased questions: recall | Est. input tokens (p50) |
|---|---|---|---|---|
| Long (30 small-talk turns) | `recent` | 0% | 0% | ~1,450 |
| Long (30 small-talk turns) | `hybrid` | **100%** | 0% | ~1,480 |
| Short (2-8 turns, all fit) | `recent` | 100% | 100% | ~390 |
| Short (2-8 turns, all fit) | `hybrid` | 100% | 100% | ~390 |
| Short (2-8 turns, all fit) | `last4` | 30% | 50% | ~280 |

- In long chats, keyword retrieval brings the early fact back for every keyword question,
  at about the same token cost (it replaces an unrelated recent turn, it does not add).
- When the whole chat fits, `hybrid` sends exactly what `recent` sends: no regression.
- **Limit**: paraphrased questions ("Which snack should I avoid?" vs "I am allergic to
  peanuts") share no words with the fact, so keyword retrieval misses them. The next step
  is dense retrieval (embeddings); only `app/memory.py` would change. We did not add it
  now because it needs an embedding model somewhere (a bigger container, more memory, or a
  new AWS service), which would change the deployment right before the demo.
- Latency numbers from a laptop are not meaningful (Metal GPU) and are not reported here;
  see the AWS results above.

## Environment variables (環境變數)

| Name | Default | Meaning |
|---|---|---|
| `GATEWAY_URL` | `http://127.0.0.1:9000` | Person B's gateway |
| `DATABASE_URL` | local docker Postgres | PostgreSQL connection |
| `API_KEYS_JSON` / `API_KEYS_FILE` | `config/api_keys.json` | Person B's key file: `{"<key>": {"user": ..., "revoked": ...}}` (git-ignored) |
| `MESSAGES_TOKEN_BUDGET` | `1536` | spec section 3 |
| `MAX_OUTPUT_TOKENS` | `256` | spec section 2 |
| `HISTORY_MAX_TURNS` | empty (no cap) | cap on earlier pairs sent (experiment) |
| `MEMORY_STRATEGY` | `hybrid` | `hybrid` (recent + relevant) or `recent` (newest only) |
| `MEMORY_KEEP_RECENT` | `2` | in `hybrid`, newest pairs always kept first |
