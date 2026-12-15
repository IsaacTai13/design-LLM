# Architecture

How this project's code is organised: which module owns which state, the data
formats and the interfaces between modules. Every Feature follows it; a change to
it is a design decision (see the log at the end), not a side effect of one Feature.

## What it must achieve

Extend (not rewrite) the teacher's W12 FastAPI gateway services/gateway/main.py so that POST /v1/chat: (1) identifies the caller only by the X-API-Key header (never body user_id, never URL), (2) rejects max_tokens outside 1..256 and messages over 1,536 counted tokens with 400 context_overflow, (3) charges a per-key fixed 60 s token quota (reserve before queueing, settle/refund after) with 429 rate_limited, (4) admits work through a bounded slot+queue (GATEWAY_SLOTS=4, MAX_QUEUE=4, QUEUE_WAIT_MS=500) returning 503 overloaded instantly when full or after the wait, (5) cancels upstream and releases slot+quota when the client disconnects, and (6) keeps the teacher's JSON fields, SSE delta/done/error events and /debug endpoints. Invariants: one gateway process, one uvicorn worker, all quota/queue state in process memory (N4); every admitted request releases its slot and settles its reservation exactly once, through one exit; rejected requests (401/400/429/503) never change the ledger; auth is checked before any other validation. Outside interfaces that must stay compatible: HTTP POST /v1/chat (JSON and SSE bodies per Shared-Specification.md section 2), GET /debug/slots, GET /debug/config (may gain fields, must never show a key), the error body {"error": <code>} with codes invalid_api_key/context_overflow/rate_limited/overloaded, the API key file named by API_KEYS_FILE, env vars (INFERENCE_URL, API_KEYS_FILE, TOKEN_COUNTER, QUOTA_TOKENS_PER_MIN, GATEWAY_SLOTS, MAX_QUEUE, QUEUE_WAIT_MS, ARTILLERY_API_KEYS, API_KEY, LLAMA_URL), the llama-server upstream API (/v1/chat/completions SSE with usage, /tokenize, /slots, /metrics, /health, /apply-template), Artillery YAML phases and load-test/keys.csv (header api_key). Copied teacher files stay byte-identical unless listed in tests/test_skeleton.py MODIFIED_FILES.

## Data shapes

| Name | Shape | Owner |
|---|---|---|
| ApiKeyFile | JSON object on disk at $API_KEYS_FILE: {"<raw key>": {"user": str, "revoked": bool, "tokens_per_minute"?: int > 0}}. api_keys.example.json in repo has the same shape (placeholder keys only, includes one load-test key with tokens_per_minute >= 53760); api_keys.json is git-ignored. Loaded once when GatewayState is built; a malformed file is a startup error, not a per-request 500. | KeyStore (main.py) |
| ApiKeyIdentity | frozen dataclass {user: str, key_id: str, tokens_per_minute: int \| None}. key_id = first 12 hex chars of sha256(raw key); the raw key never leaves KeyStore (not logged, not in /debug/config, not a ledger key). | KeyStore (main.py) |
| ErrorCode | table, the only mapping from rejection to HTTP: invalid_api_key->401, context_overflow->400, rate_limited->429, overloaded->503. Body is exactly {"error": code}, Content-Type application/json, produced by one helper error_response(code). | main.py request pipeline |
| Reservation | frozen dataclass {key_id: str, window_start: float, input_tokens: int, reserved: int}; reserved = max_tokens + input_tokens. | QuotaLedger (main.py) |
| QuotaWindow | per key_id: {window_start: float, used: int}; fixed 60 s windows from the injected clock (window_start = floor(now/60)*60). limit = identity.tokens_per_minute or QUOTA_TOKENS_PER_MIN (default 10000). Settling a reservation whose window_start is no longer current is a no-op (the new window is never charged for old work). | QuotaLedger (main.py) |
| Outcome | enum of how an admitted request ended, with its settlement in a table: COMPLETED -> settle(output_tokens = upstream usage.completion_tokens); CLIENT_DISCONNECTED (incl. asyncio.CancelledError from the client side) -> settle(output_tokens = tokens_received so far, 0 if none); UPSTREAM_FAILED (HTTP error, connection break, mid-stream break, timeout) -> refund_all; REJECTED_QUEUE_FULL / REJECTED_QUEUE_TIMEOUT -> refund_all (no slot was held). Default if code never sets it: UPSTREAM_FAILED. | Admission (main.py) |
| Ticket | object returned by Admission.acquire: {identity, reservation, outcome: Outcome, tokens_received: int, output_tokens: int \| None, closed: bool}. Handler code may only set outcome/tokens_received/output_tokens; only Ticket.close() (called from the admission context exit) releases the slot and settles. close() is idempotent. | Admission (main.py) |
| AdmissionSnapshot | {busy: int, queued: int, gateway_slots: int, max_queue: int, queue_wait_ms: int} | Admission (main.py) |
| Settings | frozen dataclass read from env by load_settings(): inference_url, api_keys_file, token_counter ('estimate'\|'llama'), quota_tokens_per_min=10000, gateway_slots=4, max_queue=4, queue_wait_ms=500, max_tokens_limit=256, max_input_tokens=1536 (the literal default 1536 appears exactly once in services/gateway/). | main.py config section |
| GatewayState | {settings: Settings, keys: KeyStore, count_tokens: async (messages) -> int, limiter: RateLimiter, ledger: QuotaLedger, admission: Admission, clock: () -> float}; one instance on app.state.gw, built by build_state(settings, *, clock=time.monotonic, count_tokens=None, limiter=None). Tests inject fakes by passing them to build_state or replacing app.state.gw. | main.py |
| MockControl | tests/mock_llama control object, thread-safe (threading.Condition): mode in {'hold' (default), 'auto'}, tokens_per_reply: int, hold_after_tokens: int \| None, fail_status: int \| None (e.g. 500), tokenize_calls: int, counters in_flight / completed / upstream_disconnects / requests_seen with headers; methods release(n), wait_until(predicate, timeout) (Condition.wait, never sleep), reset(). | tests/mock_llama |
| keys.csv | load-test/keys.csv, header line 'api_key', one key per line; generated by scripts/make_artillery_keys.py from ARTILLERY_API_KEYS; git-ignored. | scripts/make_artillery_keys.py |

## Modules

| Module | Paths | Responsible for |
|---|---|---|
| main.py config section | services/gateway/main.py | Settings via load_settings(); build_state(); error_response(); ErrorCode table. |
| KeyStore | services/gateway/main.py | Load ApiKeyFile, resolve X-API-Key to ApiKeyIdentity or None. |
| Token counters | services/gateway/main.py | estimate_tokens(messages) (CJK 1/char, others ceil(n/3), +4 per message) and llama_count_tokens via upstream /tokenize; selected by TOKEN_COUNTER. |
| RateLimiter | services/gateway/main.py | Teacher's hook, signature check(req, identity); Noop admits all. Kept as a hook; the quota decision lives in QuotaLedger, and the hook stays a pass-through policy point (F3 makes check() call ledger.reserve and return the Reservation or raise). |
| QuotaLedger | services/gateway/main.py | Owns QuotaWindow per key_id; reserve/settle/refund_all/used/remaining. |
| Admission | services/gateway/main.py | Owns busy/queued counters and the slot semaphore; acquire() queues or rejects; Ticket.close() is the single release point for slot and quota. |
| chat pipeline | services/gateway/main.py | chat(): auth -> max_tokens -> count -> limiter.check/reserve -> admission.acquire -> upstream (JSON or SSE) with disconnect watch, setting ticket fields. |
| tests/mock_llama | tests/mock_llama/ | Real HTTP llama-server stand-in on a free localhost port (uvicorn in a background thread) plus MockControl. |
| tests/conftest.py | tests/conftest.py | Fixtures: mock_llama, api_keys (temp file with key-alice/key-bob, sets API_KEYS_FILE), gateway (sets env, reloads main, serves it with uvicorn on a free port in a thread), client (httpx bound to the gateway, X-API-Key: key-alice by default). |

## State and its one owner

| State | Owner (the only writer) | How other modules change it |
|---|---|---|
| QuotaWindow per key_id | QuotaLedger | ledger.reserve(identity, max_tokens, input_tokens) -> Reservation \| None; settle/refund_all called only from Ticket.close() |
| busy / queued / slot semaphore | Admission | await admission.acquire(identity, reservation) -> Ticket (raises Overloaded); async with ticket: ...; admission.snapshot() |
| key table | KeyStore | read-only after load; keys.identify(header_value) |
| Settings | main.py config section | env vars, read once in load_settings() |
| mock counters | tests/mock_llama | MockControl methods |

## Interfaces

| Interface | Signature | Between |
|---|---|---|
| KeyStore.identify | def identify(self, raw_key: str \| None) -> ApiKeyIdentity \| None | chat pipeline -> KeyStore |
| count_tokens | async def count_tokens(messages: list[Message]) -> int | chat pipeline -> token counters |
| RateLimiter.check | async def check(self, req: ChatRequest, identity: ApiKeyIdentity, input_tokens: int) -> Reservation \| None  (None = no quota system, F2's Noop; raises RateLimited when over quota) | chat pipeline -> RateLimiter -> QuotaLedger |
| QuotaLedger.reserve | def reserve(self, identity: ApiKeyIdentity, max_tokens: int, input_tokens: int) -> Reservation \| None | RateLimiter -> QuotaLedger |
| QuotaLedger.settle / refund_all | def settle(self, identity, reservation: Reservation, output_tokens: int) -> None; def refund_all(self, identity, reservation: Reservation) -> None | Admission(Ticket.close) -> QuotaLedger |
| QuotaLedger.used | def used(self, key_id: str) -> int | tests, /debug -> QuotaLedger |
| Admission.acquire | async def acquire(self, identity, reservation: Reservation \| None) -> Ticket  (raises Overloaded('queue_full'\|'queue_timeout') after refunding) | chat pipeline -> Admission |
| Ticket context | async with ticket: ... ; ticket.wrap(async_iter) -> async_iter whose finally calls ticket.close() | chat pipeline -> Admission |
| Admission.snapshot | def snapshot(self) -> AdmissionSnapshot | /debug/config, tests -> Admission |
| error_response | def error_response(code: ErrorCode) -> JSONResponse | chat pipeline -> config section |

## Dependency direction

chat pipeline -> KeyStore, counters, RateLimiter -> QuotaLedger; chat pipeline -> Admission -> QuotaLedger (settle only via Ticket.close). QuotaLedger and KeyStore depend on nothing else. Tests depend on main.app.state.gw and MockControl; product code never imports tests.

## Failure handling

Each rejection raises or returns a typed reason mapped once through ErrorCode. Upstream exceptions set outcome UPSTREAM_FAILED and propagate to the teacher's error paths (JSON 5xx / SSE type=error). Any exit from the ticket context (normal, exception, CancelledError) calls Ticket.close() exactly once; close() is idempotent so a double exit cannot double-release.

## How to extend it

New limits are new steps in chat() before acquire; new outcomes are new rows in the Outcome table. Multi-process scale-out is explicitly out of scope (N4); it would replace QuotaLedger/Admission internals behind the same interfaces.

## Rules every change keeps

- All gateway product code stays in services/gateway/main.py; no new .py files under services/gateway/ (checkable: ls services/gateway/*.py == [main.py]).
- Request order in chat() is fixed: X-API-Key -> max_tokens in 1..256 -> count_tokens(messages) <= 1536 -> limiter.check/reserve -> admission.acquire -> upstream. A test sending a bad key plus max_tokens=1000 gets 401; rejected requests before acquire never reach the mock (requests_seen unchanged).
- ChatRequest.max_tokens has neither ge nor le; the range check is manual so 0/257 give 400 context_overflow, never 422.
- The API key is read only from the X-API-Key header; body user_id is never used for identity, quota or the request_complete log's user_id (which is identity.user).
- Raw keys appear only inside KeyStore; logs, /debug/config, ledger keys and error bodies use key_id or user (test: /debug/config text contains no key from api_keys.json).
- Every rejection body is produced by error_response(code) using the ErrorCode table; no other code builds {"error": ...} for these four codes.
- QuotaLedger is the only writer of quota windows; ledger.settle( and ledger.refund_all( appear in main.py only inside Ticket.close (grep). Before F4 exists, F3 puts both calls in one finally-based helper so F4 can move it intact.
- Admission is the only writer of busy/queued and the slot semaphore; semaphore release appears only in Ticket.close (grep, F4 test_single_release_point).
- Settlement follows the Outcome table exactly: COMPLETED settle(usage.completion_tokens); CLIENT_DISCONNECTED settle(tokens_received); UPSTREAM_FAILED and queue rejections refund_all.
- For stream=true, admission.acquire completes before StreamingResponse is constructed; a queue rejection returns 503 application/json.
- Env vars are read only in load_settings(); injectable pieces (clock, count_tokens, limiter) are parameters of build_state(); tests never monkeypatch module globals for these.
- The literal default 1536 for the input limit appears exactly once under services/gateway/.
- Tests never use time.sleep or asyncio.sleep; waiting uses MockControl.wait_until (Condition.wait) or events.
- Any edit to a copied teacher file adds it to MODIFIED_FILES in tests/test_skeleton.py with a one-line reason in the same commit.
- api_keys.example.json follows ApiKeyFile; whichever of F2/F6 lands first creates it, the other only adds entries.

## Unknowns (not verified)

- Actual structure of the teacher's main.py: whether config/httpx client are created at import time, whether the RateLimiter hook is sync or async, how SSE errors and request_complete logging are emitted. (why it matters: Decides whether conftest must importlib.reload(main) to apply env (assumed yes) and how much of the pipeline wiring fits without rewriting (N3).)
- Whether services/gateway/Dockerfile copies only main.py or the whole directory. (why it matters: Option A avoids the question; any later extra module would need a Dockerfile edit.)
- Whether Starlette runs the StreamingResponse generator's finally if the client disconnects before the first chunk is iterated. (why it matters: If not, a streaming ticket could leak a slot. F5 must test this case and, if needed, close the ticket via request disconnect polling as well as via ticket.wrap's finally (close() is idempotent).)
- Whether httpx client disconnect against a uvicorn-in-thread gateway reliably surfaces to request.is_disconnected() and cancels the upstream read so the mock counts upstream_disconnects. (why it matters: C4 tests depend on real TCP disconnects; in-process ASGITransport would not show them, which is why the fixture runs real servers.)
- Whether the teacher's upstream call reads usage.completion_tokens from the last SSE chunk in non-stream mode too. (why it matters: COMPLETED settlement needs output_tokens; tokens_received must be counted per delta for disconnect settlement.)
- Shared-Specification.md section 2 field list was not available; design relies on the fields named in F1/F5. (why it matters: If the spec names more fields, F5's test_json_schema 'exactly these keys' could conflict.)

## Decision log

- 2026-12-15 (plan, whole plan): designed: Keep the gateway one file: services/gateway/main.py gains clearly separated owner classes (KeyStore, token counters, QuotaLedger, Admission) held in one GatewayState on app.state, with the chat() handler as the only pipeline that calls them in a fixed order.. Why: The plan's checks are written against one file: F4 requires that slot release and settle/refund_all appear only inside the admission context manager by grepping main.py, F2 extends the RateLimiter hook that already lives in main.py, N3 says extend the teacher's main.py, and F6's guard reads the 1536 default under services/gateway/. Option A keeps all of these meaningful without editing the teacher's Dockerfile, and gives every piece of state exactly one owner class held in one GatewayState, so tests inject fakes (clock, counter, limiter) in one place. The single ordered pipeline in chat() means there is one way to admit a request. Not chosen: Split the gateway into modules: services/gateway/{auth.py, limits.py, quota.py, admission.py} own their state and main.py only wires them into the teacher's routes. (its cost: B would change services/gateway/Dockerfile (another MODIFIED_FILES entry and a risk the container no longer starts), make F4's grep test vacuous unless rewritten against the signed wording, and spread quota across the teacher's hook in main.py plus quota.py. Its benefit (per-file ownership) matters only if the gateway grows beyond this plan, which N4 rules out.)

<!-- agent-loop architecture data (rendered into the text above; keep both together) -->
```json
{
  "format": 1,
  "intent": "Extend (not rewrite) the teacher's W12 FastAPI gateway services/gateway/main.py so that POST /v1/chat: (1) identifies the caller only by the X-API-Key header (never body user_id, never URL), (2) rejects max_tokens outside 1..256 and messages over 1,536 counted tokens with 400 context_overflow, (3) charges a per-key fixed 60 s token quota (reserve before queueing, settle/refund after) with 429 rate_limited, (4) admits work through a bounded slot+queue (GATEWAY_SLOTS=4, MAX_QUEUE=4, QUEUE_WAIT_MS=500) returning 503 overloaded instantly when full or after the wait, (5) cancels upstream and releases slot+quota when the client disconnects, and (6) keeps the teacher's JSON fields, SSE delta/done/error events and /debug endpoints. Invariants: one gateway process, one uvicorn worker, all quota/queue state in process memory (N4); every admitted request releases its slot and settles its reservation exactly once, through one exit; rejected requests (401/400/429/503) never change the ledger; auth is checked before any other validation. Outside interfaces that must stay compatible: HTTP POST /v1/chat (JSON and SSE bodies per Shared-Specification.md section 2), GET /debug/slots, GET /debug/config (may gain fields, must never show a key), the error body {\"error\": <code>} with codes invalid_api_key/context_overflow/rate_limited/overloaded, the API key file named by API_KEYS_FILE, env vars (INFERENCE_URL, API_KEYS_FILE, TOKEN_COUNTER, QUOTA_TOKENS_PER_MIN, GATEWAY_SLOTS, MAX_QUEUE, QUEUE_WAIT_MS, ARTILLERY_API_KEYS, API_KEY, LLAMA_URL), the llama-server upstream API (/v1/chat/completions SSE with usage, /tokenize, /slots, /metrics, /health, /apply-template), Artillery YAML phases and load-test/keys.csv (header api_key). Copied teacher files stay byte-identical unless listed in tests/test_skeleton.py MODIFIED_FILES.",
  "data_shapes": [
    {
      "name": "ApiKeyFile",
      "shape": "JSON object on disk at $API_KEYS_FILE: {\"<raw key>\": {\"user\": str, \"revoked\": bool, \"tokens_per_minute\"?: int > 0}}. api_keys.example.json in repo has the same shape (placeholder keys only, includes one load-test key with tokens_per_minute >= 53760); api_keys.json is git-ignored. Loaded once when GatewayState is built; a malformed file is a startup error, not a per-request 500.",
      "owner": "KeyStore (main.py)"
    },
    {
      "name": "ApiKeyIdentity",
      "shape": "frozen dataclass {user: str, key_id: str, tokens_per_minute: int | None}. key_id = first 12 hex chars of sha256(raw key); the raw key never leaves KeyStore (not logged, not in /debug/config, not a ledger key).",
      "owner": "KeyStore (main.py)"
    },
    {
      "name": "ErrorCode",
      "shape": "table, the only mapping from rejection to HTTP: invalid_api_key->401, context_overflow->400, rate_limited->429, overloaded->503. Body is exactly {\"error\": code}, Content-Type application/json, produced by one helper error_response(code).",
      "owner": "main.py request pipeline"
    },
    {
      "name": "Reservation",
      "shape": "frozen dataclass {key_id: str, window_start: float, input_tokens: int, reserved: int}; reserved = max_tokens + input_tokens.",
      "owner": "QuotaLedger (main.py)"
    },
    {
      "name": "QuotaWindow",
      "shape": "per key_id: {window_start: float, used: int}; fixed 60 s windows from the injected clock (window_start = floor(now/60)*60). limit = identity.tokens_per_minute or QUOTA_TOKENS_PER_MIN (default 10000). Settling a reservation whose window_start is no longer current is a no-op (the new window is never charged for old work).",
      "owner": "QuotaLedger (main.py)"
    },
    {
      "name": "Outcome",
      "shape": "enum of how an admitted request ended, with its settlement in a table: COMPLETED -> settle(output_tokens = upstream usage.completion_tokens); CLIENT_DISCONNECTED (incl. asyncio.CancelledError from the client side) -> settle(output_tokens = tokens_received so far, 0 if none); UPSTREAM_FAILED (HTTP error, connection break, mid-stream break, timeout) -> refund_all; REJECTED_QUEUE_FULL / REJECTED_QUEUE_TIMEOUT -> refund_all (no slot was held). Default if code never sets it: UPSTREAM_FAILED.",
      "owner": "Admission (main.py)"
    },
    {
      "name": "Ticket",
      "shape": "object returned by Admission.acquire: {identity, reservation, outcome: Outcome, tokens_received: int, output_tokens: int | None, closed: bool}. Handler code may only set outcome/tokens_received/output_tokens; only Ticket.close() (called from the admission context exit) releases the slot and settles. close() is idempotent.",
      "owner": "Admission (main.py)"
    },
    {
      "name": "AdmissionSnapshot",
      "shape": "{busy: int, queued: int, gateway_slots: int, max_queue: int, queue_wait_ms: int}",
      "owner": "Admission (main.py)"
    },
    {
      "name": "Settings",
      "shape": "frozen dataclass read from env by load_settings(): inference_url, api_keys_file, token_counter ('estimate'|'llama'), quota_tokens_per_min=10000, gateway_slots=4, max_queue=4, queue_wait_ms=500, max_tokens_limit=256, max_input_tokens=1536 (the literal default 1536 appears exactly once in services/gateway/).",
      "owner": "main.py config section"
    },
    {
      "name": "GatewayState",
      "shape": "{settings: Settings, keys: KeyStore, count_tokens: async (messages) -> int, limiter: RateLimiter, ledger: QuotaLedger, admission: Admission, clock: () -> float}; one instance on app.state.gw, built by build_state(settings, *, clock=time.monotonic, count_tokens=None, limiter=None). Tests inject fakes by passing them to build_state or replacing app.state.gw.",
      "owner": "main.py"
    },
    {
      "name": "MockControl",
      "shape": "tests/mock_llama control object, thread-safe (threading.Condition): mode in {'hold' (default), 'auto'}, tokens_per_reply: int, hold_after_tokens: int | None, fail_status: int | None (e.g. 500), tokenize_calls: int, counters in_flight / completed / upstream_disconnects / requests_seen with headers; methods release(n), wait_until(predicate, timeout) (Condition.wait, never sleep), reset().",
      "owner": "tests/mock_llama"
    },
    {
      "name": "keys.csv",
      "shape": "load-test/keys.csv, header line 'api_key', one key per line; generated by scripts/make_artillery_keys.py from ARTILLERY_API_KEYS; git-ignored.",
      "owner": "scripts/make_artillery_keys.py"
    }
  ],
  "modules": [
    {
      "name": "main.py config section",
      "paths": [
        "services/gateway/main.py"
      ],
      "responsibility": "Settings via load_settings(); build_state(); error_response(); ErrorCode table."
    },
    {
      "name": "KeyStore",
      "paths": [
        "services/gateway/main.py"
      ],
      "responsibility": "Load ApiKeyFile, resolve X-API-Key to ApiKeyIdentity or None."
    },
    {
      "name": "Token counters",
      "paths": [
        "services/gateway/main.py"
      ],
      "responsibility": "estimate_tokens(messages) (CJK 1/char, others ceil(n/3), +4 per message) and llama_count_tokens via upstream /tokenize; selected by TOKEN_COUNTER."
    },
    {
      "name": "RateLimiter",
      "paths": [
        "services/gateway/main.py"
      ],
      "responsibility": "Teacher's hook, signature check(req, identity); Noop admits all. Kept as a hook; the quota decision lives in QuotaLedger, and the hook stays a pass-through policy point (F3 makes check() call ledger.reserve and return the Reservation or raise)."
    },
    {
      "name": "QuotaLedger",
      "paths": [
        "services/gateway/main.py"
      ],
      "responsibility": "Owns QuotaWindow per key_id; reserve/settle/refund_all/used/remaining."
    },
    {
      "name": "Admission",
      "paths": [
        "services/gateway/main.py"
      ],
      "responsibility": "Owns busy/queued counters and the slot semaphore; acquire() queues or rejects; Ticket.close() is the single release point for slot and quota."
    },
    {
      "name": "chat pipeline",
      "paths": [
        "services/gateway/main.py"
      ],
      "responsibility": "chat(): auth -> max_tokens -> count -> limiter.check/reserve -> admission.acquire -> upstream (JSON or SSE) with disconnect watch, setting ticket fields."
    },
    {
      "name": "tests/mock_llama",
      "paths": [
        "tests/mock_llama/"
      ],
      "responsibility": "Real HTTP llama-server stand-in on a free localhost port (uvicorn in a background thread) plus MockControl."
    },
    {
      "name": "tests/conftest.py",
      "paths": [
        "tests/conftest.py"
      ],
      "responsibility": "Fixtures: mock_llama, api_keys (temp file with key-alice/key-bob, sets API_KEYS_FILE), gateway (sets env, reloads main, serves it with uvicorn on a free port in a thread), client (httpx bound to the gateway, X-API-Key: key-alice by default)."
    }
  ],
  "state": [
    {
      "name": "QuotaWindow per key_id",
      "owner": "QuotaLedger",
      "writers": [
        "QuotaLedger"
      ],
      "how_others_change_it": "ledger.reserve(identity, max_tokens, input_tokens) -> Reservation | None; settle/refund_all called only from Ticket.close()"
    },
    {
      "name": "busy / queued / slot semaphore",
      "owner": "Admission",
      "writers": [
        "Admission"
      ],
      "how_others_change_it": "await admission.acquire(identity, reservation) -> Ticket (raises Overloaded); async with ticket: ...; admission.snapshot()"
    },
    {
      "name": "key table",
      "owner": "KeyStore",
      "writers": [
        "KeyStore"
      ],
      "how_others_change_it": "read-only after load; keys.identify(header_value)"
    },
    {
      "name": "Settings",
      "owner": "main.py config section",
      "writers": [
        "main.py config section"
      ],
      "how_others_change_it": "env vars, read once in load_settings()"
    },
    {
      "name": "mock counters",
      "owner": "tests/mock_llama",
      "writers": [
        "tests/mock_llama"
      ],
      "how_others_change_it": "MockControl methods"
    }
  ],
  "interfaces": [
    {
      "name": "KeyStore.identify",
      "signature": "def identify(self, raw_key: str | None) -> ApiKeyIdentity | None",
      "between": "chat pipeline -> KeyStore"
    },
    {
      "name": "count_tokens",
      "signature": "async def count_tokens(messages: list[Message]) -> int",
      "between": "chat pipeline -> token counters"
    },
    {
      "name": "RateLimiter.check",
      "signature": "async def check(self, req: ChatRequest, identity: ApiKeyIdentity, input_tokens: int) -> Reservation | None  (None = no quota system, F2's Noop; raises RateLimited when over quota)",
      "between": "chat pipeline -> RateLimiter -> QuotaLedger"
    },
    {
      "name": "QuotaLedger.reserve",
      "signature": "def reserve(self, identity: ApiKeyIdentity, max_tokens: int, input_tokens: int) -> Reservation | None",
      "between": "RateLimiter -> QuotaLedger"
    },
    {
      "name": "QuotaLedger.settle / refund_all",
      "signature": "def settle(self, identity, reservation: Reservation, output_tokens: int) -> None; def refund_all(self, identity, reservation: Reservation) -> None",
      "between": "Admission(Ticket.close) -> QuotaLedger"
    },
    {
      "name": "QuotaLedger.used",
      "signature": "def used(self, key_id: str) -> int",
      "between": "tests, /debug -> QuotaLedger"
    },
    {
      "name": "Admission.acquire",
      "signature": "async def acquire(self, identity, reservation: Reservation | None) -> Ticket  (raises Overloaded('queue_full'|'queue_timeout') after refunding)",
      "between": "chat pipeline -> Admission"
    },
    {
      "name": "Ticket context",
      "signature": "async with ticket: ... ; ticket.wrap(async_iter) -> async_iter whose finally calls ticket.close()",
      "between": "chat pipeline -> Admission"
    },
    {
      "name": "Admission.snapshot",
      "signature": "def snapshot(self) -> AdmissionSnapshot",
      "between": "/debug/config, tests -> Admission"
    },
    {
      "name": "error_response",
      "signature": "def error_response(code: ErrorCode) -> JSONResponse",
      "between": "chat pipeline -> config section"
    }
  ],
  "dependency_direction": "chat pipeline -> KeyStore, counters, RateLimiter -> QuotaLedger; chat pipeline -> Admission -> QuotaLedger (settle only via Ticket.close). QuotaLedger and KeyStore depend on nothing else. Tests depend on main.app.state.gw and MockControl; product code never imports tests.",
  "failure_handling": "Each rejection raises or returns a typed reason mapped once through ErrorCode. Upstream exceptions set outcome UPSTREAM_FAILED and propagate to the teacher's error paths (JSON 5xx / SSE type=error). Any exit from the ticket context (normal, exception, CancelledError) calls Ticket.close() exactly once; close() is idempotent so a double exit cannot double-release.",
  "extension": "New limits are new steps in chat() before acquire; new outcomes are new rows in the Outcome table. Multi-process scale-out is explicitly out of scope (N4); it would replace QuotaLedger/Admission internals behind the same interfaces.",
  "rules": [
    "All gateway product code stays in services/gateway/main.py; no new .py files under services/gateway/ (checkable: ls services/gateway/*.py == [main.py]).",
    "Request order in chat() is fixed: X-API-Key -> max_tokens in 1..256 -> count_tokens(messages) <= 1536 -> limiter.check/reserve -> admission.acquire -> upstream. A test sending a bad key plus max_tokens=1000 gets 401; rejected requests before acquire never reach the mock (requests_seen unchanged).",
    "ChatRequest.max_tokens has neither ge nor le; the range check is manual so 0/257 give 400 context_overflow, never 422.",
    "The API key is read only from the X-API-Key header; body user_id is never used for identity, quota or the request_complete log's user_id (which is identity.user).",
    "Raw keys appear only inside KeyStore; logs, /debug/config, ledger keys and error bodies use key_id or user (test: /debug/config text contains no key from api_keys.json).",
    "Every rejection body is produced by error_response(code) using the ErrorCode table; no other code builds {\"error\": ...} for these four codes.",
    "QuotaLedger is the only writer of quota windows; ledger.settle( and ledger.refund_all( appear in main.py only inside Ticket.close (grep). Before F4 exists, F3 puts both calls in one finally-based helper so F4 can move it intact.",
    "Admission is the only writer of busy/queued and the slot semaphore; semaphore release appears only in Ticket.close (grep, F4 test_single_release_point).",
    "Settlement follows the Outcome table exactly: COMPLETED settle(usage.completion_tokens); CLIENT_DISCONNECTED settle(tokens_received); UPSTREAM_FAILED and queue rejections refund_all.",
    "For stream=true, admission.acquire completes before StreamingResponse is constructed; a queue rejection returns 503 application/json.",
    "Env vars are read only in load_settings(); injectable pieces (clock, count_tokens, limiter) are parameters of build_state(); tests never monkeypatch module globals for these.",
    "The literal default 1536 for the input limit appears exactly once under services/gateway/.",
    "Tests never use time.sleep or asyncio.sleep; waiting uses MockControl.wait_until (Condition.wait) or events.",
    "Any edit to a copied teacher file adds it to MODIFIED_FILES in tests/test_skeleton.py with a one-line reason in the same commit.",
    "api_keys.example.json follows ApiKeyFile; whichever of F2/F6 lands first creates it, the other only adds entries."
  ],
  "unknowns": [
    {
      "what": "Actual structure of the teacher's main.py: whether config/httpx client are created at import time, whether the RateLimiter hook is sync or async, how SSE errors and request_complete logging are emitted.",
      "why_it_matters": "Decides whether conftest must importlib.reload(main) to apply env (assumed yes) and how much of the pipeline wiring fits without rewriting (N3)."
    },
    {
      "what": "Whether services/gateway/Dockerfile copies only main.py or the whole directory.",
      "why_it_matters": "Option A avoids the question; any later extra module would need a Dockerfile edit."
    },
    {
      "what": "Whether Starlette runs the StreamingResponse generator's finally if the client disconnects before the first chunk is iterated.",
      "why_it_matters": "If not, a streaming ticket could leak a slot. F5 must test this case and, if needed, close the ticket via request disconnect polling as well as via ticket.wrap's finally (close() is idempotent)."
    },
    {
      "what": "Whether httpx client disconnect against a uvicorn-in-thread gateway reliably surfaces to request.is_disconnected() and cancels the upstream read so the mock counts upstream_disconnects.",
      "why_it_matters": "C4 tests depend on real TCP disconnects; in-process ASGITransport would not show them, which is why the fixture runs real servers."
    },
    {
      "what": "Whether the teacher's upstream call reads usage.completion_tokens from the last SSE chunk in non-stream mode too.",
      "why_it_matters": "COMPLETED settlement needs output_tokens; tokens_received must be counted per delta for disconnect settlement."
    },
    {
      "what": "Shared-Specification.md section 2 field list was not available; design relies on the fields named in F1/F5.",
      "why_it_matters": "If the spec names more fields, F5's test_json_schema 'exactly these keys' could conflict."
    }
  ],
  "decisions": [
    {
      "when": "2026-12-15",
      "scope": "plan",
      "about": "whole plan",
      "verdict": "designed",
      "chosen": "Keep the gateway one file: services/gateway/main.py gains clearly separated owner classes (KeyStore, token counters, QuotaLedger, Admission) held in one GatewayState on app.state, with the chat() handler as the only pipeline that calls them in a fixed order.",
      "not_chosen": [
        "Split the gateway into modules: services/gateway/{auth.py, limits.py, quota.py, admission.py} own their state and main.py only wires them into the teacher's routes."
      ],
      "why": "The plan's checks are written against one file: F4 requires that slot release and settle/refund_all appear only inside the admission context manager by grepping main.py, F2 extends the RateLimiter hook that already lives in main.py, N3 says extend the teacher's main.py, and F6's guard reads the 1536 default under services/gateway/. Option A keeps all of these meaningful without editing the teacher's Dockerfile, and gives every piece of state exactly one owner class held in one GatewayState, so tests inject fakes (clock, counter, limiter) in one place. The single ordered pipeline in chat() means there is one way to admit a request.",
      "cost_of_other": "B would change services/gateway/Dockerfile (another MODIFIED_FILES entry and a risk the container no longer starts), make F4's grep test vacuous unless rewritten against the signed wording, and spread quota across the teacher's hook in main.py plus quota.py. Its benefit (per-file ownership) matters only if the gateway grows beyond this plan, which N4 rules out.",
      "contested": false
    }
  ]
}
```
