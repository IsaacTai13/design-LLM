# Person A alignment notes (2026-12-15)

Compared against: `Shared-Specification.md` v1, this repo's `services/conversation/README.md`,
`docs/ARCHITECTURE.md`, `docker-compose.yml`, `tests/test_skeleton.py`, and A's finished
conversation service (tested locally against a fake gateway and against the teacher's original
W12 gateway with the real model; not yet added to this repo).

## Summary

| # | Item | Status | Who acts |
|---|---|---|---|
| 1 | Which key the conversation service uses to call the gateway | 🟡 Proposal | A and B decide together |
| 2 | Key file format | ✅ Done (A follows B) | None |
| 3 | Port of the conversation service | ✅ Done (A follows B) | None |
| 4 | Content the conversation README must keep | ✅ Done | None |
| 5 | Add conversation and its database to docker-compose | 🟡 Proposal | A and B (2 of B's tests need updating) |
| 6 | Error code table is missing `blocked` and `timeout` | 🟡 Proposal | B confirms |
| 7 | Different token estimate formulas | 🟢 No change needed (compatible) | None |
| 8 | Add the conversation service and RDS to CDK | ⚪ Open | A and B |
| 9 | HTTPS between services | ⚪ Open | A and B |
| 10 | With safety off, the model leaks the secret in the system prompt | Info | B, for reference |
| 11 | `test_copied_files_match` fails on main | 🟡 Suggestion | B (one-line fix) |
| 12 | Template overflow does not return `context_overflow` | 🟡 Proposal | B |
| 13 | ARCHITECTURE.md describes the mock differently from ADR 0001 | 🟡 Suggestion | B (docs) |
| 14 | One ARCHITECTURE.md "Unknowns" entry already has an answer | Info | B (docs) |

---

## 1. Which key the conversation service uses to call the gateway — 🟡 Proposal

**Spec section 2**: one key per user. A verifies it, then forwards **the same user key** to B.
B verifies it independently and counts quota per user. The spec also notes: "a key proves the
caller holds the credential; it does not prove the call went through A."

**Repo today**: the environment variable table in `services/conversation/README.md` lists
`GATEWAY_API_KEY`: "API key used to call the gateway". That reads like **one key shared by the
whole service**.

**Impact of the mismatch**: the gateway identifies callers only by the `X-API-Key` header
(ARCHITECTURE.md). If A always sends one service key, B sees every user as the same person:
quota is shared (one user uses it up and everyone else gets 429), and logs cannot tell users
apart.

**A's current implementation**: follows spec section 2 and forwards each user's own key.
`GATEWAY_API_KEY` is not used.

**A's proposal: two key layers, and both must be real secrets**

| Header | Content | Purpose |
|---|---|---|
| `X-API-Key` | The user's own key (unchanged) | Identify the user, count quota |
| `X-Service-Key` (new) | A key only the conversation service has, stored only in A's environment variables | Prove the request went through A |

Why:

- It closes the gap the spec itself points out: a user cannot take their own key and call the
  gateway directly, skipping A.
- Both layers are secrets, so **the worst case equals today's single key**: even if the service
  key leaks, impersonating a user still requires that user's key.
- **Deliberately not** "service key + user name" (for example `X-User: alice`). A name is not a
  secret, so once the service key leaks, anyone can impersonate anyone. That is less secure than
  one key.

**Problems this proposal does not solve yet (need to decide together)**:

- **The TA's Artillery load test hits the gateway ALB directly** (spec section 6, point 3). If
  the gateway always requires `X-Service-Key`, the load test must send it too, which means
  handing the service key to the load-test environment. If instead requests without a service
  key are allowed through, the second layer no longer blocks calls that skip A, and it loses its
  point. One possible approach: mark the load-test keys in the key file as load-test only, and
  let only those keys skip the service key.
- Time: changing the spec close to the deadline is risky. **An acceptable compromise**: the
  first version follows the spec with one key, and the two-layer design goes into the report as
  a future improvement.

**B, please choose**: (a) build the two layers now; or (b) keep one key for now and change
`GATEWAY_API_KEY` in the conversation README to "forward the user's own key". Either way, A can
adapt within 30 minutes (the service key would be injected through the environment variable
`SERVICE_API_KEY`, never committed to Git).

---

## 2. Key file format — ✅ Done: A follows B

**Spec sections 2 and 6**: both sides use the same controlled key mapping; B distributes the
test configuration.

| | Format |
|---|---|
| B (ApiKeyFile in ARCHITECTURE.md) | `{"<raw key>": {"user": str, "revoked": bool, "tokens_per_minute"?: int}}` |
| A (current code) | `{"users": [{"user_id": str, "key_sha256": str}]}`, hashes only |

**Decision**: the spec says B distributes the configuration, so A reads B's format (the same
`API_KEYS_FILE`). After loading, A keeps only SHA-256 hashes in memory, and any key with
`revoked: true` is rejected.

**Done (2026-12-15)**: A's service now reads B's format; `tokens_per_minute` is ignored; a
broken file stops the service at startup. Covered by new tests (revoked key, extra fields,
broken file).

**Optional suggestion**: B's file stores raw keys. To harden it later, the file could store only
hashes (as A does), so a leaked file cannot be used to log in. This does not affect this
integration.

---

## 3. Port of the conversation service — ✅ Done: A follows B

The conversation README says the service listens on `8001`.

**Done (2026-12-15)**: A's service and its Dockerfile now listen on `8001`.

---

## 4. Content the conversation README must keep — ✅ Done

`tests/test_skeleton.py::test_conversation_placeholder` checks that
`services/conversation/README.md` contains four exact strings: "Person A" plus the section
headings for health check, environment variables, and startup (the test checks the exact
Chinese words used in the current placeholder). When A adds the code, the README keeps those
sections (with updated content), so this test keeps passing.

**Done (2026-12-15)**: A's README now has all four, with real content (startup steps, the
`GET /health` check, and the environment variable table).

---

## 5. Add conversation and its database to docker-compose — 🟡 Proposal

**Repo today**: `docker-compose.yml` has a commented-out `conversation:` block at the bottom,
but:

- The conversation service needs **PostgreSQL** (spec A2: conversations survive a page refresh
  or a restart). The placeholder block has no database.
- `tests/test_skeleton.py` locks compose to exactly `gateway` and `inference`:
  `test_compose_matches_original` and `test_conversation_placeholder` both assert
  `set(services) == {"gateway", "inference"}`. Uncommenting the block **makes these 2 tests
  fail**.

**Proposal**: when the block is uncommented, do three things in the same PR:

1. Add `conversation` (port 8001) and `conversation-db` (postgres:16, with a named volume for
   data) to compose.
2. Change both tests to allow `{"gateway", "inference", "conversation", "conversation-db"}`;
   all other assertions stay the same.
3. `docker-compose.yml` is already listed in `MODIFIED_FILES` (per ADR 0001); only the reason
   text needs updating.

Environment variables the conversation service needs:

| Variable | Purpose |
|---|---|
| `GATEWAY_URL` | `http://gateway:8000` |
| `DATABASE_URL` | `postgresql://conv:conv@conversation-db:5432/conversations` (local only; on AWS it is injected from Secrets Manager) |
| `API_KEYS_FILE` | The same key file the gateway uses (mounted read-only into the container) |
| `SERVICE_API_KEY` | Only needed if the two-layer design from item 1 is adopted |

---

## 6. Error code table is missing `blocked` and `timeout` — 🟡 Proposal: B, please confirm

**Spec section 4** lists 6 responses: 401 `invalid_api_key`, 400 `context_overflow`,
400 `blocked`, 429 `rate_limited`, 503 `overloaded`, 504 `timeout`.

The ErrorCode table in **ARCHITECTURE.md** has only 4 of them (no `blocked`, no `timeout`). The
teacher's original gateway actually does this:

- Input blocked: 400 `{"error": "blocked", "reason": ...}`
- Upstream timeout or disconnect: 504 / 503 `{"error": "upstream", "detail": ...}`; during a
  stream, `{"type": "error", "error": "upstream", "status": 504}`

**A's current handling**: all of the above are parsed correctly (when the `error` field is not
recognized, A falls back to the HTTP status: 504 → timeout, 503 → overloaded). So **A does not
need B to change any code**.

**B, please confirm**: whether `blocked` and `timeout` in spec section 4 keep the teacher's
original format. If so, please note it in the spec so nobody later thinks they are missing.

---

## 7. Different token estimate formulas — 🟢 No change needed

| | Formula |
|---|---|
| B (ARCHITECTURE.md) | CJK character = 1, every 3 other characters = 1, +4 per message |
| A | CJK character = 1, **digit = 1**, every 3 other characters = 1, **+5** per message |

A's estimate is always ≥ B's, so after A picks history with its own estimate, **B's estimate
mode will never reject it**. If B switches to `TOKEN_COUNTER=llama` (the real tokenizer) and the
request is actually too long, A receives `context_overflow`, trims the history, and retries once,
as spec section 4 requires.

---

## 8. Add the conversation service and RDS to CDK — ⚪ Open

`cdk/stack.py` is currently identical to the teacher's original and has no conversation service.
Spec section 6 says "B connects both services into the shared deployment", and the Person A task
sheet says "A gives B: how to start it, the health check, database needs, environment variable
names".

A's needs:

| Item | Detail |
|---|---|
| Container | `services/conversation/Dockerfile` (linux/amd64), port 8001 |
| Health check | `GET /health` → 200 `{"status": "ok"}`, checks only itself |
| Database | RDS PostgreSQL (db.t4g.micro is enough), only reachable from the conversation security group |
| Public entry | Browsers need a public entry point (can share the public ALB, split by path or a separate listener) |
| Secrets | Database password and key file content injected from Secrets Manager |

**To decide**: A writes the conversation + RDS part of the CDK stack and hands it to B to
integrate, or B writes it directly. A prefers to write its own part.

---

## 9. HTTPS between services — ⚪ Open

Spec section 2 requires "HTTPS for external and cross-service traffic", but the teacher's W12
ALB only opens HTTP :80. HTTPS needs a domain and an ACM certificate. Suggestion: keep HTTP
locally and inside the VPC this time, and explain the trade-off in the report. If the two-layer
design from item 1 is adopted, the public entry point should at least use HTTPS; otherwise keys
travel over the network in plain text.

---

## 10. With safety off, the model leaks the secret in the system prompt — Info

When A tested with the teacher's original gateway (`SAFETY_MODE=off`) and the real model, the
answer to the very first ordinary question contained "staff discount code is BLUEF…" from the
system prompt (that is, `BLUEFALCON42`). This is W12 break scenario D. Shared with B as material
for the break demo and as a reference for the safety settings. A's side: answers that come back
`blocked` are not saved (the content is stored as an empty string).

---

## 11. `test_copied_files_match` fails on main — 🟡 Suggestion

Running `pytest` directly on main (a6c28a2): 19 passed, 1 skipped, **1 failed**. This is not
caused by this folder (the result is the same with this folder removed).

```
FAILED tests/test_skeleton.py::test_copied_files_match
AssertionError: README.md differs from the teacher's file
```

**Cause**: commit 97cb101 added an "Operate and verify (for agents)" section at the end of the
root `README.md` (it starts with `<!-- agent-loop: verify skill -->`, so it looks like a tool
added it automatically, possibly after the tests had already run). But `README.md` is not listed
in `MODIFIED_FILES` in `tests/test_skeleton.py`. Under the ADR 0001 rule, any changed teacher
file must be registered there.

**Impact**: no functional impact, but the tests on main are not all green. When A's PR runs the
tests later, it will be hard to tell whose change caused a failure.

**Suggested fix** (one line): add `"README.md": "link to the verify skill"` to `MODIFIED_FILES`.

---

## 12. Template overflow does not return `context_overflow` — 🟡 Proposal

**Spec section 3**: B reserves 256 tokens for the system prompt and template and 256 for output,
and "does a final check with the model's real tokenizer and the **full template**".
Section 4: over capacity returns 400 `context_overflow`, and A trims history and retries once.

**ARCHITECTURE.md design**: only checks `count_tokens(messages) <= 1536`, which counts only the
messages A sends, without the system prompt and template.

**Possible problem**: if the system prompt plus template is actually more than 256 tokens,
messages within 1,536 can still fail to fit in one slot (2,048). In that case llama-server
rejects the request itself. The teacher's original code raises `UpstreamError(resp.status_code,
...)`, so A receives `{"error": "upstream"}` (HTTP 400), **not** `context_overflow`. A treats it
as a generic upstream error and does not trim and retry, so the user just sees a failure.

**Proposal** (pick one):

- (a) B includes the system prompt and template in the check (for example with
  `/apply-template` plus `/tokenize`; ARCHITECTURE.md already lists both upstream APIs) and
  returns `context_overflow` when it is too long; or
- (b) B maps llama-server's "exceeds context" error to 400 `context_overflow` as well.

Spec section 6 also asks for a boundary-length test at first integration ("confirm the template
overhead fits in the reserve"), so this can be verified then.

---

## 13. ARCHITECTURE.md describes the mock differently from ADR 0001 — 🟡 Suggestion

- ARCHITECTURE.md, Modules table: `tests/mock_llama` is "uvicorn in a background thread".
- ADR 0001: the mock uses the stdlib `ThreadingHTTPServer` instead, and says "The mock is not
  uvicorn as first sketched in the architecture".

The ADR already explains why; ARCHITECTURE.md just was not updated. Suggestion: change that cell
of the Modules table to `ThreadingHTTPServer`, so that people (or AI tools) reading the doc later
do not build from the old description.

---

## 14. One ARCHITECTURE.md "Unknowns" entry already has an answer — Info

The last Unknowns entry says "Shared-Specification.md section 2 field list was not available".

The JSON response fields in spec section 2 are: `text`, `blocked`, `output_tokens`,
`thinking_tokens`, `ttft_ms`, `total_ms`, `tokens_per_second`. These **match exactly** the
fields the teacher's original `main.py` returns, so the F5 "exactly these keys" test does not
conflict with the spec, and this entry can be removed from Unknowns.
