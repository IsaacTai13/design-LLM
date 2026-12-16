# Architecture

How this project's code is organised: which module owns which state, the data
formats and the interfaces between modules. Every Feature follows it; a change to
it is a design decision (see the log at the end), not a side effect of one Feature.

## What it must achieve

Keep the signed M1 design (F1-F5 merged: one-file gateway services/gateway/main.py with KeyStore, token counters, QuotaLedger, Admission/Ticket, one ordered chat() pipeline) and extend it for M2 (F6-F9) without splitting any state. M2 must: (F7) make docs/Shared-Specification.md v1.1 the project's single source of the wire rules (error table: invalid_api_key 401, context_overflow 400, rate_limited 429, overloaded 503 only for queue full / slot wait > 500 ms, timeout 504 only for non-stream before the first token, upstream 502 for unreachable / reset / upstream 5xx, blocked 400 in the teacher's format; streams never get HTTP 504, they get SSE {type:error,error:timeout}); (F8) run gateway+inference+conversation+db from the root docker-compose.yml, with gateway and conversation reading the SAME ApiKeyFile read-only at /run/keys/api_keys.json, and the gateway failing at startup with a message naming the path and api_keys.example.json when API_KEYS_FILE is set but missing or a directory; (F9) classify every upstream failure once into a typed kind so 503 means only 'busy'; (F6) carry X-API-Key in Artillery (keys.csv) and measure_throughput.py (MEASURE_API_KEY), give load-test keys a per-minute quota >= ceil(req_per_min/keys) x (1536+256) (53,760 for one key at 30 req/min), and write docs/RUNBOOK.md. Invariants kept from M1: one gateway process/worker, all quota/queue state in memory (N4); every admitted request releases its slot and settles its reservation exactly once via Ticket.close(); rejected requests never change the ledger; auth before any other check; raw keys never leave KeyStore; nothing under services/conversation/ changes (N2); no cdk deploy / aws commands / model downloads (N1, N5); no keys in URLs (N6). Outside interfaces: POST /v1/chat JSON+SSE (spec section 2), error bodies {error: code} plus the teacher's {error:'upstream',detail} and {error:'blocked',reason}, SSE events delta/done/error, GET /debug/slots|config|metrics, ApiKeyFile (read by gateway AND conversation), env vars (INFERENCE_URL, INFERENCE_READ_TIMEOUT_S, API_KEYS_FILE, TOKEN_COUNTER, QUOTA_TOKENS_PER_MIN, GATEWAY_SLOTS, MAX_QUEUE, QUEUE_WAIT_MS, LOAD_TEST_API_KEYS, MEASURE_API_KEY, LLAMA_URL), root docker-compose.yml service names/ports, load-test/keys.csv (header api_key), Artillery phases (60 s x 30, 240 s x 12), the llama-server API.

## Data shapes

| Name | Shape | Owner |
|---|---|---|
| ApiKeyFile | JSON object on disk: {"<raw key>": {"user": str, "revoked": bool, "tokens_per_minute"?: int > 0}}. Shared format read by TWO programs: gateway KeyStore (strict: revoked must be a bool) and conversation app/auth.load_key_table (loose). Every entry written anywhere MUST carry user and revoked so both readers see the same set. Load-test keys are entries whose user starts with 'loadtest' (e.g. loadtest-1..loadtest-4). api_keys.example.json (fake keys only) has 4 such keys each with tokens_per_minute >= 30 x (Settings.max_input_tokens + Settings.max_tokens_limit) = 53,760; api_keys.json is git-ignored. In compose both services mount ./api_keys.json read-only at /run/keys/api_keys.json (bind.create_host_path: false). | KeyStore (main.py) defines and validates it; files are user-provided |
| KeyFileError | startup failure raised by KeyStore.from_file when API_KEYS_FILE is set but the path does not exist or is a directory (or is unreadable/malformed). Message contains the path and the literal 'api_keys.example.json' (e.g. 'API_KEYS_FILE=/run/keys/api_keys.json is missing or a directory; copy api_keys.example.json to api_keys.json'). Never contains a raw key. Empty API_KEYS_FILE keeps the M1 behaviour (log api_keys_missing, reject all). | KeyStore (main.py) |
| ApiKeyIdentity | frozen dataclass {user: str, key_id: str (first 12 hex of sha256(raw key)), tokens_per_minute: int \| None} | KeyStore (main.py) |
| ErrorCode | str enum, 5 rows, the only table from a gateway rejection to HTTP: invalid_api_key->401, context_overflow->400, rate_limited->429, overloaded->503, timeout->504. error_response(code) -> {"error": code} application/json. blocked and upstream are NOT ErrorCodes: they keep the teacher's formats ({error:'blocked',reason} 400; {error:'upstream',detail} 502). | main.py config section |
| UpstreamFailure | str enum set exactly once where an upstream exception is caught (generate() and the llama counter): UNREACHABLE (httpx.ConnectError, ConnectTimeout, PoolTimeout), TIMEOUT_BEFORE_FIRST_TOKEN (ReadTimeout/WriteTimeout while stats['ttft_ms'] is None), BROKEN (any other httpx.HTTPError incl. RemoteProtocolError/ReadError, and ReadTimeout after the first token = mid-stream stall), BAD_STATUS (upstream answered non-200, any status incl. 400/500/503). Rendering table UPSTREAM_RENDER: TIMEOUT_BEFORE_FIRST_TOKEN -> JSON error_response(ErrorCode.TIMEOUT) 504 / SSE {type:'error',error:'timeout'}; every other kind -> JSON {error:'upstream',detail} status 502 / SSE {type:'error',error:'upstream',status:502,detail}. No kind ever renders 503 or context_overflow. | main.py upstream section |
| UpstreamError | exception {kind: UpstreamFailure, upstream_status: int \| None (the status llama-server sent, for logs/detail only), message: str}. The HTTP status sent to the client is derived from kind via UPSTREAM_RENDER, never from upstream_status. | main.py upstream section |
| Reservation | frozen dataclass {key_id: str, window_start: float, input_tokens: int, reserved: int}; reserved = max_tokens + input_tokens | QuotaLedger (main.py) |
| QuotaWindow | per key_id {window_start: float, used: int}; fixed 60 s windows from the injected clock; limit = identity.tokens_per_minute or QUOTA_TOKENS_PER_MIN (10000); settling an old window is a no-op | QuotaLedger (main.py) |
| Outcome | enum with settlement table: COMPLETED -> settle(usage.completion_tokens); CLIENT_DISCONNECTED -> settle(tokens_received); UPSTREAM_FAILED (every UpstreamFailure kind, including timeout) -> refund_all; REJECTED_QUEUE_FULL / REJECTED_QUEUE_TIMEOUT -> refund_all. Default UPSTREAM_FAILED. F9 adds no row. | Admission (main.py) |
| Ticket | {identity, reservation, outcome: Outcome, tokens_received: int, output_tokens: int \| None, closed: bool}; only Ticket.close() releases slot and settles; idempotent | Admission (main.py) |
| AdmissionSnapshot | {busy: int, queued: int, gateway_slots: int, max_queue: int, queue_wait_ms: int}; shown by /debug/config | Admission (main.py) |
| Settings | frozen dataclass from load_settings(): inference_url, api_keys_file, token_counter, max_tokens_limit=256, max_input_tokens=1536 (the literal default 1536 appears exactly once under services/gateway/), quota_tokens_per_min=10000, gateway_slots=4, max_queue=4, queue_wait_ms=500 | main.py config section |
| GatewayState | {settings, keys: KeyStore, count_tokens, limiter, clock, ledger: QuotaLedger, admission: Admission}; one instance on app.state.gw from build_state(); built at import, so KeyFileError makes the process fail to start | main.py |
| MockControl | tests/mock_llama, threading.Condition based: mode 'hold'\|'auto' (hold waits BEFORE sending the status line), tokens_per_reply, hold_after_tokens (stall after N tokens), fail_status (any HTTP status), break_next (reset the connection), tokenize_calls, in_flight, completed, upstream_disconnects, requests_seen; release(n), wait_until(pred, timeout), reset(). Server is stdlib ThreadingHTTPServer (not uvicorn), one thread per connection, no concurrency cap. Any new failure mode (F9) is a new MockControl field, released by an Event/Condition, never a sleep. | tests/mock_llama |
| ComposeServices | root docker-compose.yml services exactly {gateway, inference, conversation, db}. gateway and conversation: environment API_KEYS_FILE=/run/keys/api_keys.json; volumes long syntax {type: bind, source: ./api_keys.json, target: /run/keys/api_keys.json, read_only: true, bind: {create_host_path: false}}. conversation: build ./services/conversation, ports 8001:8001, GATEWAY_URL http://gateway:8000, DATABASE_URL to db, no API_KEYS_JSON, no GATEWAY_API_KEY. db: volumes ./services/conversation/docker/initdb:/docker-entrypoint-initdb.d:ro and named volume conversation-data. inference block identical to the teacher's. gateway stays one replica, one worker. | docker-compose.yml (F8) |
| keys.csv | load-test/keys.csv: first line 'api_key', then one raw key per line; git-ignored; generated only by scripts/make_artillery_keys.py: from LOAD_TEST_API_KEYS (comma-separated, blanks stripped, all used in order) or else --keys-file <ApiKeyFile> (non-revoked entries whose user starts with 'loadtest', sorted by user, first --count, default 4; fewer than --count -> exit 2 with a message, no partial file). | scripts/make_artillery_keys.py |
| ArtilleryPayload | both load-test YAMLs: config.payload is a list of two entries, prompts.csv (unchanged fields) and keys.csv (fields: [api_key]); each request has headers {X-API-Key: '{{ api_key }}'}; phases unchanged (load-test.yml 60 s arrivalCount 30, containment 240 s arrivalCount 12); no key literal in either file. | load-test/ (F6) |
| SharedSpec | docs/Shared-Specification.md v1.1: sections 1-6 from the _brief original plus Changelog (one entry each for sections 2,3,4,5,6), a 待辦 section; section 4 error table mirrors ErrorCode + blocked + upstream exactly as in the ErrorCode/UpstreamFailure shapes above. | docs (F7); gateway behaviour must match it |

## Modules

| Module | Paths | Responsible for |
|---|---|---|
| main.py config section | services/gateway/main.py | Settings/load_settings, build_state, ErrorCode (5 rows incl. TIMEOUT), error_response. |
| KeyStore | services/gateway/main.py | Load/validate ApiKeyFile; raise KeyFileError naming the path and api_keys.example.json; identify(). |
| Token counters | services/gateway/main.py | estimate_tokens and llama /tokenize; llama failures raise UpstreamError with a kind (connect failure -> UNREACHABLE, non-200 -> BAD_STATUS). |
| QuotaLedger | services/gateway/main.py | Unchanged from M1. |
| Admission | services/gateway/main.py | Unchanged from M1; timeout is UPSTREAM_FAILED -> refund_all, slot released by Ticket.close. |
| main.py upstream section | services/gateway/main.py | UpstreamFailure, UpstreamError(kind, upstream_status, message), classify_upstream(exc, first_token_seen) -> UpstreamFailure, UPSTREAM_RENDER table, upstream_json(exc) -> Response, upstream_event(exc) -> dict. |
| chat pipeline | services/gateway/main.py | Unchanged order; its three upstream except-blocks call upstream_json / upstream_event instead of building bodies. |
| tests/mock_llama | tests/mock_llama/ | ThreadingHTTPServer stand-in + MockControl (hold before first byte, stall, fail_status, reset). |
| make_artillery_keys | scripts/make_artillery_keys.py | Only writer of load-test/keys.csv. |
| measure_throughput | scripts/measure_throughput.py | Reads MEASURE_API_KEY into X-API-Key; exit 2 with a hint if unset. |
| compose | docker-compose.yml | ComposeServices wiring; shared read-only key mount. |
| docs | docs/Shared-Specification.md, docs/spec-sync/, docs/RUNBOOK.md, docs/ARCHITECTURE.md, docs/skills/verify-llm-architect/ | Spec v1.1, spec-sync response, runbook, verify skill pages. |

## State and its one owner

| State | Owner (the only writer) | How other modules change it |
|---|---|---|
| QuotaWindow per key_id | QuotaLedger | reserve via RateLimiter.check; settle/refund_all only from Ticket.close |
| busy / queued / slot semaphore | Admission | admission.acquire -> Ticket; Ticket.close |
| key table | KeyStore | read-only after KeyStore.from_file; keys.identify(header) |
| upstream failure kind | main.py upstream section | classify_upstream() inside the except blocks of generate() and the llama counter; handlers only read exc.kind through upstream_json/upstream_event |
| load-test/keys.csv | make_artillery_keys | run scripts/make_artillery_keys.py |
| Settings | main.py config section | env vars read in load_settings() |
| mock counters/modes | tests/mock_llama | MockControl methods/fields |

## Interfaces

| Interface | Signature | Between |
|---|---|---|
| KeyStore.from_file | @classmethod def from_file(cls, path: str) -> KeyStore  (raises KeyFileError(path) if path set and not a regular readable file; ValueError on bad entries) | build_state -> KeyStore |
| classify_upstream | def classify_upstream(exc: httpx.HTTPError \| None, *, first_token_seen: bool, upstream_status: int \| None = None) -> UpstreamFailure | generate / llama counter -> upstream section |
| upstream_json | def upstream_json(exc: UpstreamError) -> JSONResponse  (TIMEOUT_BEFORE_FIRST_TOKEN -> error_response(ErrorCode.TIMEOUT); else {error:'upstream',detail} 502) | chat pipeline -> upstream section |
| upstream_event | def upstream_event(exc: UpstreamError) -> dict  ({type:'error',error:'timeout'} or {type:'error',error:'upstream',status:502,detail}) | stream_events -> upstream section |
| error_response | def error_response(code: ErrorCode) -> JSONResponse | chat pipeline, upstream section -> config section |
| Admission.acquire / Ticket | unchanged from M1 | chat pipeline -> Admission |
| make_artillery_keys CLI | python scripts/make_artillery_keys.py [--keys-file PATH] [--count N=4] [--out load-test/keys.csv]; env LOAD_TEST_API_KEYS wins over --keys-file; exit 2 when no source or too few keys | user/runbook -> make_artillery_keys |
| measure_throughput CLI | MEASURE_API_KEY=<key> python scripts/measure_throughput.py --slots N [...]; unset -> stderr hint, exit 2 | user/runbook -> measure_throughput |

## Dependency direction

chat pipeline -> KeyStore, counters, RateLimiter -> QuotaLedger; chat pipeline -> Admission -> QuotaLedger; generate/counters -> upstream section -> config section (ErrorCode). Scripts depend only on ApiKeyFile/keys.csv formats, never import main.py. Tests depend on main.app.state.gw, MockControl, and may import main.Settings for constants; product code never imports tests.

## Failure handling

An upstream exception is classified once at its catch site; handlers render by table; outcome stays UPSTREAM_FAILED so Ticket.close refunds and releases. Missing key file fails startup with a self-explaining message instead of a 401 storm. Script misuse exits 2 with a hint, never writes a partial keys.csv.

## How to extend it

A new upstream failure kind is one enum row + one UPSTREAM_RENDER row; a new client-visible code is one ErrorCode row.

## Rules every change keeps

- All gateway product code stays in services/gateway/main.py; ls services/gateway/*.py == [main.py].
- Request order in chat() is unchanged: X-API-Key -> max_tokens 1..256 -> count_tokens <= 1536 -> input safety -> limiter.check -> admission.acquire -> upstream.
- ErrorCode has exactly 5 members {invalid_api_key, context_overflow, rate_limited, overloaded, timeout} with statuses {401,400,429,503,504}; bodies for these come only from error_response().
- The client-visible status of an upstream failure comes only from UPSTREAM_RENDER keyed by UpstreamError.kind; the literal pattern status_code=exc.status (or any status taken from upstream) does not appear in main.py (grep).
- 503 is produced only by error_response(ErrorCode.OVERLOADED) from the Overloaded branch; no UpstreamError path can yield 503 (grep: no UpstreamError(503 and no 503 in the upstream section).
- TIMEOUT is used only for ReadTimeout/WriteTimeout before the first token (stats['ttft_ms'] is None); connect/pool timeouts are UNREACHABLE (502); a timeout after the first token is BROKEN (502, SSE error upstream).
- Upstream 4xx (incl. 400) renders as upstream 502, never as context_overflow (the conversation service retries only on context_overflow).
- Every UpstreamFailure leaves ticket.outcome = UPSTREAM_FAILED, so Ticket.close refunds the whole reservation and releases the slot; F9 adds no Outcome row and no release/settle call outside Ticket.close.
- SSE upstream error event keeps the teacher's shape {type:'error',error:'upstream',status,detail} with status 502; timeout event is exactly {type:'error',error:'timeout'} (extra keys allowed only if the spec section 4 lists them); a done event still follows an error event as today.
- KeyStore.from_file is the only gateway code that opens API_KEYS_FILE; a set-but-missing or directory path raises at build_state (import) with a message containing the path and 'api_keys.example.json' and no raw key.
- Every entry written to an ApiKeyFile (example or test fixture) has 'user' (str) and 'revoked' (bool); load-test entries have user starting with 'loadtest' and tokens_per_minute >= 30 * (Settings.max_input_tokens + Settings.max_tokens_limit), computed in tests from Settings defaults, not hard-coded.
- Raw keys never appear in logs, /debug/config, error bodies, YAML files, docs or committed CSVs; load-test/keys.csv and api_keys.json stay in .gitignore.
- load-test/keys.csv is written only by scripts/make_artillery_keys.py; the env var is LOAD_TEST_API_KEYS (ARTILLERY_API_KEYS from the M1 doc is retired); measure_throughput.py reads only MEASURE_API_KEY and sends it only as X-API-Key, never in the URL or body.
- Nothing under services/conversation/ and docs/spec-sync/person-a-findings-2026-12-15.md changes; tests never import services/conversation code in the pytest process (subprocess or text read only).
- Root docker-compose.yml: services exactly {gateway, inference, conversation, db}; inference block identical to the teacher's; gateway has no replicas/deploy scaling and no --workers change; no GATEWAY_API_KEY anywhere; conversation has no API_KEYS_JSON.
- docs/Shared-Specification.md section 4 is the source for the error table; when gateway behaviour and spec disagree the Feature that changes one changes the other in the same commit.
- Env vars are read only in load_settings() or the teacher's existing import-time globals; tests set env before the gateway fixture loads main.py and never monkeypatch module globals.
- Tests never call time.sleep/asyncio.sleep; new mock behaviours are MockControl fields released via Condition/Event (test_no_sleep).
- Any edit to a copied teacher file (main.py, docker-compose.yml, load-test/*.yml, scripts/measure_throughput.py, README.md) is registered in tests/test_skeleton.py MODIFIED_FILES with a one-line reason in the same commit.
- No cdk deploy, aws CLI calls or model downloads in code, docs commands or tests (existing cloud-command scan); the RUNBOOK AWS section only says it waits for the AWS meeting.
- docs/ARCHITECTURE.md text is rendered from the architecture data; a Feature that must edit it changes only the passage its done-criteria name (F7: Modules mock row + Unknowns; F9: error codes).

## Unknowns (not verified)

- Whether httpx raises ReadTimeout (not RemoteProtocolError) when the mock holds before sending the status line for longer than INFERENCE_READ_TIMEOUT_S. (why it matters: TIMEOUT_BEFORE_FIRST_TOKEN relies on the exception class; if headers-wait surfaces differently the classifier needs that class too. F9's test_timeout_before_first_token_json will show it.)
- Whether Starlette has already sent the 200 status line before the first SSE body chunk when the stream times out before the first token. (why it matters: The spec says streams never get HTTP 504; current code constructs StreamingResponse after acquire, which sends headers before iterating, so assumed yes.)
- How llama-server reports a prompt over context (status and body). (why it matters: Rendered as upstream 502 for now; the calibration test (F6) saves the body to docs/calibration/upstream-400-body.txt for the next meeting.)
- Default selection of 4 keys from --keys-file (user prefix 'loadtest') is this design's choice; the plan only says 'default 4'. (why it matters: If the user wants another marker, ApiKeyFile would need a field, which conversation's loader would also see (it ignores unknown fields, so safe).)
- 37 tracked entries under pytest-of-tisaac/ (pytest basetemp symlinks committed by mistake); no Feature removes them. (why it matters: They pollute git diffs (F7's test_conversation_untouched uses git diff) and are not in .gitignore; should be removed in a hygiene change the user approves.)
- Docker behaviour of bind.create_host_path: false with a missing ./api_keys.json (compose refuses to start vs. creates nothing). (why it matters: F8 relies on it to avoid the 'directory named api_keys.json' trap; not testable here without Docker, KeyFileError is the backstop.)
- AWS: gateway reads API_KEYS_FILE only while conversation uses API_KEYS_JSON there. (why it matters: Listed as 待辦 in F7; any later change adds a second source to KeyStore.from_file, which must stay the only loader.)

## Decision log

- 2026-12-15 (plan, whole plan): designed: Keep the gateway one file: services/gateway/main.py gains clearly separated owner classes (KeyStore, token counters, QuotaLedger, Admission) held in one GatewayState on app.state, with the chat() handler as the only pipeline that calls them in a fixed order.. Why: The plan's checks are written against one file: F4 requires that slot release and settle/refund_all appear only inside the admission context manager by grepping main.py, F2 extends the RateLimiter hook that already lives in main.py, N3 says extend the teacher's main.py, and F6's guard reads the 1536 default under services/gateway/. Option A keeps all of these meaningful without editing the teacher's Dockerfile, and gives every piece of state exactly one owner class held in one GatewayState, so tests inject fakes (clock, counter, limiter) in one place. The single ordered pipeline in chat() means there is one way to admit a request. Not chosen: Split the gateway into modules: services/gateway/{auth.py, limits.py, quota.py, admission.py} own their state and main.py only wires them into the teacher's routes. (its cost: B would change services/gateway/Dockerfile (another MODIFIED_FILES entry and a risk the container no longer starts), make F4's grep test vacuous unless rewritten against the signed wording, and spread quota across the teacher's hook in main.py plus quota.py. Its benefit (per-file ownership) matters only if the gateway grows beyond this plan, which N4 rules out.)
- 2026-12-16 (plan, whole plan): designed: Typed upstream failures: classify each upstream exception once into UpstreamFailure where it is caught, and render JSON/SSE from one UPSTREAM_RENDER table; key-file startup errors live in KeyStore.from_file; scripts and compose own their own files.. Why: F9's rule is 'the same failure gives the same code in JSON and in SSE, and no upstream failure ever gives 503'. In A the kind is decided once, where the httpx exception is caught (the only place that knows both the exception type and whether the first token arrived), and the 3 render sites (tokenize, non-stream, stream) look it up in one table, so test_upstream_failures_are_502 and the timeout tests check one function each. The tokenize failure (before any ticket exists) uses the same path. Admission/Ticket.close, the single release point the M1 design and BACKGROUND (D23) protect, is not touched: timeout is just UPSTREAM_FAILED -> refund_all, which already releases the slot (test_timeout_releases_slot). The rest of M2 has no competing structure: the key-file error belongs to KeyStore (the only reader of API_KEYS_FILE in the gateway); keys.csv has one writer script; compose owns the cross-service wiring. The one-file gateway decision from 2026-12-15 still holds (the Dockerfile still COPYs only main.py). Not chosen: Outcome-driven rendering: keep UpstreamError(status) raw and extend the Admission Outcome enum with UPSTREAM_TIMEOUT / UPSTREAM_BROKEN; the Ticket (Admission) decides both the settlement and the client-visible error from its outcome, and handlers ask the ticket to render. (its cost: B would let three code sites write the failure kind (non-stream handler, stream generator, tokenize path), and needs a separate mapping for tokenize failures because they happen before admission. It would also make Admission render HTTP, so F9 would edit Ticket.close's neighbourhood and add two Outcome rows that both settle as refund_all: more places for 503/502 to drift apart. Nothing in the plan needs that.)

<!-- agent-loop architecture data (rendered into the text above; keep both together) -->
```json
{
  "format": 1,
  "intent": "Keep the signed M1 design (F1-F5 merged: one-file gateway services/gateway/main.py with KeyStore, token counters, QuotaLedger, Admission/Ticket, one ordered chat() pipeline) and extend it for M2 (F6-F9) without splitting any state. M2 must: (F7) make docs/Shared-Specification.md v1.1 the project's single source of the wire rules (error table: invalid_api_key 401, context_overflow 400, rate_limited 429, overloaded 503 only for queue full / slot wait > 500 ms, timeout 504 only for non-stream before the first token, upstream 502 for unreachable / reset / upstream 5xx, blocked 400 in the teacher's format; streams never get HTTP 504, they get SSE {type:error,error:timeout}); (F8) run gateway+inference+conversation+db from the root docker-compose.yml, with gateway and conversation reading the SAME ApiKeyFile read-only at /run/keys/api_keys.json, and the gateway failing at startup with a message naming the path and api_keys.example.json when API_KEYS_FILE is set but missing or a directory; (F9) classify every upstream failure once into a typed kind so 503 means only 'busy'; (F6) carry X-API-Key in Artillery (keys.csv) and measure_throughput.py (MEASURE_API_KEY), give load-test keys a per-minute quota >= ceil(req_per_min/keys) x (1536+256) (53,760 for one key at 30 req/min), and write docs/RUNBOOK.md. Invariants kept from M1: one gateway process/worker, all quota/queue state in memory (N4); every admitted request releases its slot and settles its reservation exactly once via Ticket.close(); rejected requests never change the ledger; auth before any other check; raw keys never leave KeyStore; nothing under services/conversation/ changes (N2); no cdk deploy / aws commands / model downloads (N1, N5); no keys in URLs (N6). Outside interfaces: POST /v1/chat JSON+SSE (spec section 2), error bodies {error: code} plus the teacher's {error:'upstream',detail} and {error:'blocked',reason}, SSE events delta/done/error, GET /debug/slots|config|metrics, ApiKeyFile (read by gateway AND conversation), env vars (INFERENCE_URL, INFERENCE_READ_TIMEOUT_S, API_KEYS_FILE, TOKEN_COUNTER, QUOTA_TOKENS_PER_MIN, GATEWAY_SLOTS, MAX_QUEUE, QUEUE_WAIT_MS, LOAD_TEST_API_KEYS, MEASURE_API_KEY, LLAMA_URL), root docker-compose.yml service names/ports, load-test/keys.csv (header api_key), Artillery phases (60 s x 30, 240 s x 12), the llama-server API.",
  "data_shapes": [
    {
      "name": "ApiKeyFile",
      "shape": "JSON object on disk: {\"<raw key>\": {\"user\": str, \"revoked\": bool, \"tokens_per_minute\"?: int > 0}}. Shared format read by TWO programs: gateway KeyStore (strict: revoked must be a bool) and conversation app/auth.load_key_table (loose). Every entry written anywhere MUST carry user and revoked so both readers see the same set. Load-test keys are entries whose user starts with 'loadtest' (e.g. loadtest-1..loadtest-4). api_keys.example.json (fake keys only) has 4 such keys each with tokens_per_minute >= 30 x (Settings.max_input_tokens + Settings.max_tokens_limit) = 53,760; api_keys.json is git-ignored. In compose both services mount ./api_keys.json read-only at /run/keys/api_keys.json (bind.create_host_path: false).",
      "owner": "KeyStore (main.py) defines and validates it; files are user-provided"
    },
    {
      "name": "KeyFileError",
      "shape": "startup failure raised by KeyStore.from_file when API_KEYS_FILE is set but the path does not exist or is a directory (or is unreadable/malformed). Message contains the path and the literal 'api_keys.example.json' (e.g. 'API_KEYS_FILE=/run/keys/api_keys.json is missing or a directory; copy api_keys.example.json to api_keys.json'). Never contains a raw key. Empty API_KEYS_FILE keeps the M1 behaviour (log api_keys_missing, reject all).",
      "owner": "KeyStore (main.py)"
    },
    {
      "name": "ApiKeyIdentity",
      "shape": "frozen dataclass {user: str, key_id: str (first 12 hex of sha256(raw key)), tokens_per_minute: int | None}",
      "owner": "KeyStore (main.py)"
    },
    {
      "name": "ErrorCode",
      "shape": "str enum, 5 rows, the only table from a gateway rejection to HTTP: invalid_api_key->401, context_overflow->400, rate_limited->429, overloaded->503, timeout->504. error_response(code) -> {\"error\": code} application/json. blocked and upstream are NOT ErrorCodes: they keep the teacher's formats ({error:'blocked',reason} 400; {error:'upstream',detail} 502).",
      "owner": "main.py config section"
    },
    {
      "name": "UpstreamFailure",
      "shape": "str enum set exactly once where an upstream exception is caught (generate() and the llama counter): UNREACHABLE (httpx.ConnectError, ConnectTimeout, PoolTimeout), TIMEOUT_BEFORE_FIRST_TOKEN (ReadTimeout/WriteTimeout while stats['ttft_ms'] is None), BROKEN (any other httpx.HTTPError incl. RemoteProtocolError/ReadError, and ReadTimeout after the first token = mid-stream stall), BAD_STATUS (upstream answered non-200, any status incl. 400/500/503). Rendering table UPSTREAM_RENDER: TIMEOUT_BEFORE_FIRST_TOKEN -> JSON error_response(ErrorCode.TIMEOUT) 504 / SSE {type:'error',error:'timeout'}; every other kind -> JSON {error:'upstream',detail} status 502 / SSE {type:'error',error:'upstream',status:502,detail}. No kind ever renders 503 or context_overflow.",
      "owner": "main.py upstream section"
    },
    {
      "name": "UpstreamError",
      "shape": "exception {kind: UpstreamFailure, upstream_status: int | None (the status llama-server sent, for logs/detail only), message: str}. The HTTP status sent to the client is derived from kind via UPSTREAM_RENDER, never from upstream_status.",
      "owner": "main.py upstream section"
    },
    {
      "name": "Reservation",
      "shape": "frozen dataclass {key_id: str, window_start: float, input_tokens: int, reserved: int}; reserved = max_tokens + input_tokens",
      "owner": "QuotaLedger (main.py)"
    },
    {
      "name": "QuotaWindow",
      "shape": "per key_id {window_start: float, used: int}; fixed 60 s windows from the injected clock; limit = identity.tokens_per_minute or QUOTA_TOKENS_PER_MIN (10000); settling an old window is a no-op",
      "owner": "QuotaLedger (main.py)"
    },
    {
      "name": "Outcome",
      "shape": "enum with settlement table: COMPLETED -> settle(usage.completion_tokens); CLIENT_DISCONNECTED -> settle(tokens_received); UPSTREAM_FAILED (every UpstreamFailure kind, including timeout) -> refund_all; REJECTED_QUEUE_FULL / REJECTED_QUEUE_TIMEOUT -> refund_all. Default UPSTREAM_FAILED. F9 adds no row.",
      "owner": "Admission (main.py)"
    },
    {
      "name": "Ticket",
      "shape": "{identity, reservation, outcome: Outcome, tokens_received: int, output_tokens: int | None, closed: bool}; only Ticket.close() releases slot and settles; idempotent",
      "owner": "Admission (main.py)"
    },
    {
      "name": "AdmissionSnapshot",
      "shape": "{busy: int, queued: int, gateway_slots: int, max_queue: int, queue_wait_ms: int}; shown by /debug/config",
      "owner": "Admission (main.py)"
    },
    {
      "name": "Settings",
      "shape": "frozen dataclass from load_settings(): inference_url, api_keys_file, token_counter, max_tokens_limit=256, max_input_tokens=1536 (the literal default 1536 appears exactly once under services/gateway/), quota_tokens_per_min=10000, gateway_slots=4, max_queue=4, queue_wait_ms=500",
      "owner": "main.py config section"
    },
    {
      "name": "GatewayState",
      "shape": "{settings, keys: KeyStore, count_tokens, limiter, clock, ledger: QuotaLedger, admission: Admission}; one instance on app.state.gw from build_state(); built at import, so KeyFileError makes the process fail to start",
      "owner": "main.py"
    },
    {
      "name": "MockControl",
      "shape": "tests/mock_llama, threading.Condition based: mode 'hold'|'auto' (hold waits BEFORE sending the status line), tokens_per_reply, hold_after_tokens (stall after N tokens), fail_status (any HTTP status), break_next (reset the connection), tokenize_calls, in_flight, completed, upstream_disconnects, requests_seen; release(n), wait_until(pred, timeout), reset(). Server is stdlib ThreadingHTTPServer (not uvicorn), one thread per connection, no concurrency cap. Any new failure mode (F9) is a new MockControl field, released by an Event/Condition, never a sleep.",
      "owner": "tests/mock_llama"
    },
    {
      "name": "ComposeServices",
      "shape": "root docker-compose.yml services exactly {gateway, inference, conversation, db}. gateway and conversation: environment API_KEYS_FILE=/run/keys/api_keys.json; volumes long syntax {type: bind, source: ./api_keys.json, target: /run/keys/api_keys.json, read_only: true, bind: {create_host_path: false}}. conversation: build ./services/conversation, ports 8001:8001, GATEWAY_URL http://gateway:8000, DATABASE_URL to db, no API_KEYS_JSON, no GATEWAY_API_KEY. db: volumes ./services/conversation/docker/initdb:/docker-entrypoint-initdb.d:ro and named volume conversation-data. inference block identical to the teacher's. gateway stays one replica, one worker.",
      "owner": "docker-compose.yml (F8)"
    },
    {
      "name": "keys.csv",
      "shape": "load-test/keys.csv: first line 'api_key', then one raw key per line; git-ignored; generated only by scripts/make_artillery_keys.py: from LOAD_TEST_API_KEYS (comma-separated, blanks stripped, all used in order) or else --keys-file <ApiKeyFile> (non-revoked entries whose user starts with 'loadtest', sorted by user, first --count, default 4; fewer than --count -> exit 2 with a message, no partial file).",
      "owner": "scripts/make_artillery_keys.py"
    },
    {
      "name": "ArtilleryPayload",
      "shape": "both load-test YAMLs: config.payload is a list of two entries, prompts.csv (unchanged fields) and keys.csv (fields: [api_key]); each request has headers {X-API-Key: '{{ api_key }}'}; phases unchanged (load-test.yml 60 s arrivalCount 30, containment 240 s arrivalCount 12); no key literal in either file.",
      "owner": "load-test/ (F6)"
    },
    {
      "name": "SharedSpec",
      "shape": "docs/Shared-Specification.md v1.1: sections 1-6 from the _brief original plus Changelog (one entry each for sections 2,3,4,5,6), a 待辦 section; section 4 error table mirrors ErrorCode + blocked + upstream exactly as in the ErrorCode/UpstreamFailure shapes above.",
      "owner": "docs (F7); gateway behaviour must match it"
    }
  ],
  "modules": [
    {
      "name": "main.py config section",
      "paths": [
        "services/gateway/main.py"
      ],
      "responsibility": "Settings/load_settings, build_state, ErrorCode (5 rows incl. TIMEOUT), error_response."
    },
    {
      "name": "KeyStore",
      "paths": [
        "services/gateway/main.py"
      ],
      "responsibility": "Load/validate ApiKeyFile; raise KeyFileError naming the path and api_keys.example.json; identify()."
    },
    {
      "name": "Token counters",
      "paths": [
        "services/gateway/main.py"
      ],
      "responsibility": "estimate_tokens and llama /tokenize; llama failures raise UpstreamError with a kind (connect failure -> UNREACHABLE, non-200 -> BAD_STATUS)."
    },
    {
      "name": "QuotaLedger",
      "paths": [
        "services/gateway/main.py"
      ],
      "responsibility": "Unchanged from M1."
    },
    {
      "name": "Admission",
      "paths": [
        "services/gateway/main.py"
      ],
      "responsibility": "Unchanged from M1; timeout is UPSTREAM_FAILED -> refund_all, slot released by Ticket.close."
    },
    {
      "name": "main.py upstream section",
      "paths": [
        "services/gateway/main.py"
      ],
      "responsibility": "UpstreamFailure, UpstreamError(kind, upstream_status, message), classify_upstream(exc, first_token_seen) -> UpstreamFailure, UPSTREAM_RENDER table, upstream_json(exc) -> Response, upstream_event(exc) -> dict."
    },
    {
      "name": "chat pipeline",
      "paths": [
        "services/gateway/main.py"
      ],
      "responsibility": "Unchanged order; its three upstream except-blocks call upstream_json / upstream_event instead of building bodies."
    },
    {
      "name": "tests/mock_llama",
      "paths": [
        "tests/mock_llama/"
      ],
      "responsibility": "ThreadingHTTPServer stand-in + MockControl (hold before first byte, stall, fail_status, reset)."
    },
    {
      "name": "make_artillery_keys",
      "paths": [
        "scripts/make_artillery_keys.py"
      ],
      "responsibility": "Only writer of load-test/keys.csv."
    },
    {
      "name": "measure_throughput",
      "paths": [
        "scripts/measure_throughput.py"
      ],
      "responsibility": "Reads MEASURE_API_KEY into X-API-Key; exit 2 with a hint if unset."
    },
    {
      "name": "compose",
      "paths": [
        "docker-compose.yml"
      ],
      "responsibility": "ComposeServices wiring; shared read-only key mount."
    },
    {
      "name": "docs",
      "paths": [
        "docs/Shared-Specification.md",
        "docs/spec-sync/",
        "docs/RUNBOOK.md",
        "docs/ARCHITECTURE.md",
        "docs/skills/verify-llm-architect/"
      ],
      "responsibility": "Spec v1.1, spec-sync response, runbook, verify skill pages."
    }
  ],
  "state": [
    {
      "name": "QuotaWindow per key_id",
      "owner": "QuotaLedger",
      "writers": [
        "QuotaLedger"
      ],
      "how_others_change_it": "reserve via RateLimiter.check; settle/refund_all only from Ticket.close"
    },
    {
      "name": "busy / queued / slot semaphore",
      "owner": "Admission",
      "writers": [
        "Admission"
      ],
      "how_others_change_it": "admission.acquire -> Ticket; Ticket.close"
    },
    {
      "name": "key table",
      "owner": "KeyStore",
      "writers": [
        "KeyStore"
      ],
      "how_others_change_it": "read-only after KeyStore.from_file; keys.identify(header)"
    },
    {
      "name": "upstream failure kind",
      "owner": "main.py upstream section",
      "writers": [
        "main.py upstream section"
      ],
      "how_others_change_it": "classify_upstream() inside the except blocks of generate() and the llama counter; handlers only read exc.kind through upstream_json/upstream_event"
    },
    {
      "name": "load-test/keys.csv",
      "owner": "make_artillery_keys",
      "writers": [
        "make_artillery_keys"
      ],
      "how_others_change_it": "run scripts/make_artillery_keys.py"
    },
    {
      "name": "Settings",
      "owner": "main.py config section",
      "writers": [
        "main.py config section"
      ],
      "how_others_change_it": "env vars read in load_settings()"
    },
    {
      "name": "mock counters/modes",
      "owner": "tests/mock_llama",
      "writers": [
        "tests/mock_llama"
      ],
      "how_others_change_it": "MockControl methods/fields"
    }
  ],
  "interfaces": [
    {
      "name": "KeyStore.from_file",
      "signature": "@classmethod def from_file(cls, path: str) -> KeyStore  (raises KeyFileError(path) if path set and not a regular readable file; ValueError on bad entries)",
      "between": "build_state -> KeyStore"
    },
    {
      "name": "classify_upstream",
      "signature": "def classify_upstream(exc: httpx.HTTPError | None, *, first_token_seen: bool, upstream_status: int | None = None) -> UpstreamFailure",
      "between": "generate / llama counter -> upstream section"
    },
    {
      "name": "upstream_json",
      "signature": "def upstream_json(exc: UpstreamError) -> JSONResponse  (TIMEOUT_BEFORE_FIRST_TOKEN -> error_response(ErrorCode.TIMEOUT); else {error:'upstream',detail} 502)",
      "between": "chat pipeline -> upstream section"
    },
    {
      "name": "upstream_event",
      "signature": "def upstream_event(exc: UpstreamError) -> dict  ({type:'error',error:'timeout'} or {type:'error',error:'upstream',status:502,detail})",
      "between": "stream_events -> upstream section"
    },
    {
      "name": "error_response",
      "signature": "def error_response(code: ErrorCode) -> JSONResponse",
      "between": "chat pipeline, upstream section -> config section"
    },
    {
      "name": "Admission.acquire / Ticket",
      "signature": "unchanged from M1",
      "between": "chat pipeline -> Admission"
    },
    {
      "name": "make_artillery_keys CLI",
      "signature": "python scripts/make_artillery_keys.py [--keys-file PATH] [--count N=4] [--out load-test/keys.csv]; env LOAD_TEST_API_KEYS wins over --keys-file; exit 2 when no source or too few keys",
      "between": "user/runbook -> make_artillery_keys"
    },
    {
      "name": "measure_throughput CLI",
      "signature": "MEASURE_API_KEY=<key> python scripts/measure_throughput.py --slots N [...]; unset -> stderr hint, exit 2",
      "between": "user/runbook -> measure_throughput"
    }
  ],
  "dependency_direction": "chat pipeline -> KeyStore, counters, RateLimiter -> QuotaLedger; chat pipeline -> Admission -> QuotaLedger; generate/counters -> upstream section -> config section (ErrorCode). Scripts depend only on ApiKeyFile/keys.csv formats, never import main.py. Tests depend on main.app.state.gw, MockControl, and may import main.Settings for constants; product code never imports tests.",
  "failure_handling": "An upstream exception is classified once at its catch site; handlers render by table; outcome stays UPSTREAM_FAILED so Ticket.close refunds and releases. Missing key file fails startup with a self-explaining message instead of a 401 storm. Script misuse exits 2 with a hint, never writes a partial keys.csv.",
  "extension": "A new upstream failure kind is one enum row + one UPSTREAM_RENDER row; a new client-visible code is one ErrorCode row.",
  "rules": [
    "All gateway product code stays in services/gateway/main.py; ls services/gateway/*.py == [main.py].",
    "Request order in chat() is unchanged: X-API-Key -> max_tokens 1..256 -> count_tokens <= 1536 -> input safety -> limiter.check -> admission.acquire -> upstream.",
    "ErrorCode has exactly 5 members {invalid_api_key, context_overflow, rate_limited, overloaded, timeout} with statuses {401,400,429,503,504}; bodies for these come only from error_response().",
    "The client-visible status of an upstream failure comes only from UPSTREAM_RENDER keyed by UpstreamError.kind; the literal pattern status_code=exc.status (or any status taken from upstream) does not appear in main.py (grep).",
    "503 is produced only by error_response(ErrorCode.OVERLOADED) from the Overloaded branch; no UpstreamError path can yield 503 (grep: no UpstreamError(503 and no 503 in the upstream section).",
    "TIMEOUT is used only for ReadTimeout/WriteTimeout before the first token (stats['ttft_ms'] is None); connect/pool timeouts are UNREACHABLE (502); a timeout after the first token is BROKEN (502, SSE error upstream).",
    "Upstream 4xx (incl. 400) renders as upstream 502, never as context_overflow (the conversation service retries only on context_overflow).",
    "Every UpstreamFailure leaves ticket.outcome = UPSTREAM_FAILED, so Ticket.close refunds the whole reservation and releases the slot; F9 adds no Outcome row and no release/settle call outside Ticket.close.",
    "SSE upstream error event keeps the teacher's shape {type:'error',error:'upstream',status,detail} with status 502; timeout event is exactly {type:'error',error:'timeout'} (extra keys allowed only if the spec section 4 lists them); a done event still follows an error event as today.",
    "KeyStore.from_file is the only gateway code that opens API_KEYS_FILE; a set-but-missing or directory path raises at build_state (import) with a message containing the path and 'api_keys.example.json' and no raw key.",
    "Every entry written to an ApiKeyFile (example or test fixture) has 'user' (str) and 'revoked' (bool); load-test entries have user starting with 'loadtest' and tokens_per_minute >= 30 * (Settings.max_input_tokens + Settings.max_tokens_limit), computed in tests from Settings defaults, not hard-coded.",
    "Raw keys never appear in logs, /debug/config, error bodies, YAML files, docs or committed CSVs; load-test/keys.csv and api_keys.json stay in .gitignore.",
    "load-test/keys.csv is written only by scripts/make_artillery_keys.py; the env var is LOAD_TEST_API_KEYS (ARTILLERY_API_KEYS from the M1 doc is retired); measure_throughput.py reads only MEASURE_API_KEY and sends it only as X-API-Key, never in the URL or body.",
    "Nothing under services/conversation/ and docs/spec-sync/person-a-findings-2026-12-15.md changes; tests never import services/conversation code in the pytest process (subprocess or text read only).",
    "Root docker-compose.yml: services exactly {gateway, inference, conversation, db}; inference block identical to the teacher's; gateway has no replicas/deploy scaling and no --workers change; no GATEWAY_API_KEY anywhere; conversation has no API_KEYS_JSON.",
    "docs/Shared-Specification.md section 4 is the source for the error table; when gateway behaviour and spec disagree the Feature that changes one changes the other in the same commit.",
    "Env vars are read only in load_settings() or the teacher's existing import-time globals; tests set env before the gateway fixture loads main.py and never monkeypatch module globals.",
    "Tests never call time.sleep/asyncio.sleep; new mock behaviours are MockControl fields released via Condition/Event (test_no_sleep).",
    "Any edit to a copied teacher file (main.py, docker-compose.yml, load-test/*.yml, scripts/measure_throughput.py, README.md) is registered in tests/test_skeleton.py MODIFIED_FILES with a one-line reason in the same commit.",
    "No cdk deploy, aws CLI calls or model downloads in code, docs commands or tests (existing cloud-command scan); the RUNBOOK AWS section only says it waits for the AWS meeting.",
    "docs/ARCHITECTURE.md text is rendered from the architecture data; a Feature that must edit it changes only the passage its done-criteria name (F7: Modules mock row + Unknowns; F9: error codes)."
  ],
  "unknowns": [
    {
      "what": "Whether httpx raises ReadTimeout (not RemoteProtocolError) when the mock holds before sending the status line for longer than INFERENCE_READ_TIMEOUT_S.",
      "why_it_matters": "TIMEOUT_BEFORE_FIRST_TOKEN relies on the exception class; if headers-wait surfaces differently the classifier needs that class too. F9's test_timeout_before_first_token_json will show it."
    },
    {
      "what": "Whether Starlette has already sent the 200 status line before the first SSE body chunk when the stream times out before the first token.",
      "why_it_matters": "The spec says streams never get HTTP 504; current code constructs StreamingResponse after acquire, which sends headers before iterating, so assumed yes."
    },
    {
      "what": "How llama-server reports a prompt over context (status and body).",
      "why_it_matters": "Rendered as upstream 502 for now; the calibration test (F6) saves the body to docs/calibration/upstream-400-body.txt for the next meeting."
    },
    {
      "what": "Default selection of 4 keys from --keys-file (user prefix 'loadtest') is this design's choice; the plan only says 'default 4'.",
      "why_it_matters": "If the user wants another marker, ApiKeyFile would need a field, which conversation's loader would also see (it ignores unknown fields, so safe)."
    },
    {
      "what": "37 tracked entries under pytest-of-tisaac/ (pytest basetemp symlinks committed by mistake); no Feature removes them.",
      "why_it_matters": "They pollute git diffs (F7's test_conversation_untouched uses git diff) and are not in .gitignore; should be removed in a hygiene change the user approves."
    },
    {
      "what": "Docker behaviour of bind.create_host_path: false with a missing ./api_keys.json (compose refuses to start vs. creates nothing).",
      "why_it_matters": "F8 relies on it to avoid the 'directory named api_keys.json' trap; not testable here without Docker, KeyFileError is the backstop."
    },
    {
      "what": "AWS: gateway reads API_KEYS_FILE only while conversation uses API_KEYS_JSON there.",
      "why_it_matters": "Listed as 待辦 in F7; any later change adds a second source to KeyStore.from_file, which must stay the only loader."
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
    },
    {
      "when": "2026-12-16",
      "scope": "plan",
      "about": "whole plan",
      "verdict": "designed",
      "chosen": "Typed upstream failures: classify each upstream exception once into UpstreamFailure where it is caught, and render JSON/SSE from one UPSTREAM_RENDER table; key-file startup errors live in KeyStore.from_file; scripts and compose own their own files.",
      "not_chosen": [
        "Outcome-driven rendering: keep UpstreamError(status) raw and extend the Admission Outcome enum with UPSTREAM_TIMEOUT / UPSTREAM_BROKEN; the Ticket (Admission) decides both the settlement and the client-visible error from its outcome, and handlers ask the ticket to render."
      ],
      "why": "F9's rule is 'the same failure gives the same code in JSON and in SSE, and no upstream failure ever gives 503'. In A the kind is decided once, where the httpx exception is caught (the only place that knows both the exception type and whether the first token arrived), and the 3 render sites (tokenize, non-stream, stream) look it up in one table, so test_upstream_failures_are_502 and the timeout tests check one function each. The tokenize failure (before any ticket exists) uses the same path. Admission/Ticket.close, the single release point the M1 design and BACKGROUND (D23) protect, is not touched: timeout is just UPSTREAM_FAILED -> refund_all, which already releases the slot (test_timeout_releases_slot). The rest of M2 has no competing structure: the key-file error belongs to KeyStore (the only reader of API_KEYS_FILE in the gateway); keys.csv has one writer script; compose owns the cross-service wiring. The one-file gateway decision from 2026-12-15 still holds (the Dockerfile still COPYs only main.py).",
      "cost_of_other": "B would let three code sites write the failure kind (non-stream handler, stream generator, tokenize path), and needs a separate mapping for tokenize failures because they happen before admission. It would also make Admission render HTTP, so F9 would edit Ticket.close's neighbourhood and add two Outcome rows that both settle as refund_all: more places for 503/502 to drift apart. Nothing in the plan needs that.",
      "contested": false
    }
  ]
}
```
