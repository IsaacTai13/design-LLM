# API key check and per-request limits

## Sub-features

- Only callers whose `X-API-Key` header holds a non-revoked key from the file named by `API_KEYS_FILE` are served.
  Missing, unknown, empty or revoked key (or a key only in the URL) → HTTP 401, body exactly `{"error":"invalid_api_key"}`; the model gets no request.
- The caller's identity comes from the key only; `user_id` in the body is ignored (logs show the key's user).
- `max_tokens` outside 1–256 → 400 `{"error":"context_overflow"}` (also for `"stream": true`, as JSON before any stream).
- Input over 1,536 tokens → 400 `{"error":"context_overflow"}`. Default count: CJK character = 1, other characters = 1 per 3 (rounded up), +4 per message. `TOKEN_COUNTER=llama` counts with the upstream `/tokenize`.
- Order: key first, then `max_tokens`, then input size. A bad key with `max_tokens` 1000 gets 401.
- `/debug/config` never shows a key.

## How to get to it (user POV)

Person A's service or the TA's Artillery run sends `POST /v1/chat` with the `X-API-Key` header they were given.

## Driving it

Preconditions: packages from `requirements-dev.txt` installed; see `docs/skills/verify-llm-architect/SKILL.md` `## Launch` and run its `## Doctor` first. Type a literal folder of your choice wherever `<run>` appears (e.g. `.verify-runs/run-1`). Evidence is text only (this is an HTTP API, no screen): keep `<run>/smoke.txt` and the pytest output.

- One-shot check of the running gateway: `python3 docs/skills/verify-llm-architect/scripts/smoke.py <run>` — prints and saves `<run>/smoke.txt`: first line `gateway under test: .../services/gateway/main.py sha256 ...`; valid key → 200 (JSON and SSE); empty key → `401 {"error":"invalid_api_key"}`; `max_tokens` 1000, 0 and 257 → `400 {"error":"context_overflow"}`; `max_tokens` 1 and 256 → 200; body `"user_id": "bob"` sent with alice's key → 200 and `request_complete user_id: ['alice']`; last line `RESULT PASS`.
- Key checks (criteria 2, 3, 4, 9): `python -m pytest tests/test_auth.py -v` — all pass, including `test_missing_wrong_and_url_keys_get_401` (no key, empty, unknown, wrong case, key only in `?api_key=` → 401, mock `requests_seen == []`), `test_revoked_key_gets_401`, `test_bad_key_beats_bad_max_tokens` (401 not 400), `test_body_user_id_ignored` (limiter gets `alice`, JSON and SSE logs say `alice`), `test_debug_config_hides_keys`.
- Size limits (criteria 5, 8, 9): `python -m pytest tests/test_input_limits.py -v` — all pass: `max_tokens` 0/257/1000 → 400 `context_overflow` (JSON and stream), 1 and 256 → 200; injected counter 1,536 → 200, 1,537 → 400 with no request at the mock; counter not called when `max_tokens` is bad.
- Token counting (criteria 6, 7): `python -m pytest tests/test_token_counter.py -v` — all pass: `estimate_tokens` values for fixed strings (e.g. `我在Northeastern讀書` = 12); `TOKEN_COUNTER=llama` calls the mock `/tokenize`.
- Copied teacher files (criterion 10): `python -m pytest tests/test_skeleton.py -v` — `test_copied_files_match` passes (`services/gateway/main.py` is in `MODIFIED_FILES` with its reason). `test_manifest_matches_source` is skipped unless the teacher's folder is present.
- Whole suite, regression unchanged (criterion 11): `python -m pytest tests -q` — everything passes (one skip as above); `tests/test_regression.py` runs with a key.
- Manual: start `python3 docs/skills/verify-llm-architect/scripts/serve_with_mock.py <run> --seconds 120` (writes `<run>/urls.txt`), then run the three `curl` commands with `X-API-Key` in `SKILL.md` `## Drive` (200, 401, 400).

## Gotchas

- The key file is read once when the gateway starts; restart after editing it. A malformed file stops startup.
- Keys are case-sensitive; an empty header counts as missing.
- With `TOKEN_COUNTER=llama` the count depends on the model's tokenizer, so a message can pass the estimate and still get 400.

## Code

`services/gateway/main.py`: `load_settings`, `KeyStore`, `estimate_tokens`, `build_state`, `error_response`, `chat`. Tests: `tests/test_auth.py`, `tests/test_input_limits.py`, `tests/test_token_counter.py`.
