---
name: verify-llm-architect
description: Launch and check the INFO 7375 LLM gateway (services/gateway/main.py) against the mock llama-server, with no real model. Use when you need to run the project's tests, start the gateway locally, or send a chat request with an X-API-Key and keep the evidence.
---

# Verify the LLM gateway (Person B)

This folder is also reachable as `docs/skills/verify-design-llm` (a link).

## Surface

- HTTP gateway: `POST /v1/chat` (JSON or SSE with `"stream": true`), `GET /health`,
  `GET /debug/slots`, `GET /debug/metrics`, `GET /debug/config`.
- Upstream in tests: the mock llama-server in `tests/mock_llama/` (a real HTTP server on a
  free localhost port, controlled by `MockControl`: `mode` `hold`/`auto`, `release(n)`,
  `wait_until(...)`, counters `in_flight`, `completed`, `upstream_disconnects`).
- API key check: `POST /v1/chat` needs an `X-API-Key` header whose key is in the file named
  by `API_KEYS_FILE` and not revoked; otherwise 401 `{"error":"invalid_api_key"}`.
  `max_tokens` outside 1–256 or input over 1,536 tokens gives 400 `{"error":"context_overflow"}`.
- Per-key quota: each key may use `QUOTA_TOKENS_PER_MIN` tokens (default 10000; a key's
  `tokens_per_minute` overrides it) per 60-second fixed window; over it gives 429
  `{"error":"rate_limited"}`. See `features/per-key-quota.md`.
- Slot and queue limit: `GATEWAY_SLOTS` (default 4) requests run at once, up to `MAX_QUEUE`
  (default 4) wait at most `QUEUE_WAIT_MS` (default 500); otherwise 503 `{"error":"overloaded"}`.
  See `features/queue-limit.md`.
- Client disconnect: when a client hangs up mid-answer (stream or JSON) the gateway cancels the
  model request (mock `upstream_disconnects` +1), `busy` in `/debug/config` returns to 0 and the
  key pays only input + tokens received. See `features/disconnect-release.md`.
- Not available yet: AWS deployment and load tests through the ALB.

## Launch

From the repository root, with the packages in `requirements-dev.txt` installed:

1. `python3 docs/skills/verify-llm-architect/scripts/smoke.py <run>` — copies `api_keys.example.json`
   to `<run>/api_keys.json`, points `API_KEYS_FILE` at it, starts the mock and the gateway on free
   ports, sends a JSON and an SSE chat with a valid `X-API-Key` (200), one without a valid key
   (401 `invalid_api_key`), `max_tokens` 1000/0/257 (400 `context_overflow`), 1/256 (200) and a
   body `user_id` of `bob` (logged as the key's user), writes
   `<run>/smoke.txt`, stops both. Type a literal folder for `<run>`, e.g. `.verify-runs/run-1`.
2. For manual driving: `python3 docs/skills/verify-llm-architect/scripts/serve_with_mock.py <run> --seconds 120`
   (gateway on `http://127.0.0.1:8000`, mock replies at once; URLs in `<run>/urls.txt`). It uses
   `<run>/api_keys.json` as `API_KEYS_FILE`, copying `api_keys.example.json` there first if missing.

Key file: the gateway accepts only the keys in the JSON file named by `API_KEYS_FILE`
(`{"<key>": {"user": str, "revoked": bool, "tokens_per_minute": int (optional)}}`). For your own
runs, copy `api_keys.example.json` to `api_keys.json` (git-ignored) at the repository root,
replace every placeholder key with your own long random value, and start the gateway with
`API_KEYS_FILE` set to that file's path. Never commit `api_keys.json`. Without `API_KEYS_FILE`
every request gets 401. `TOKEN_COUNTER=llama` counts input with the upstream `/tokenize`
instead of the built-in estimate.

## Doctor

- `python -m pytest tests/test_skeleton.py -q` — the teacher files are the right, unmodified
  copies (SHA-256 manifest `tests/fixtures/w12_manifest.json`) and the layout is complete.
- After `smoke.py`: `cat <run>/smoke.txt` — the first line names the `services/gateway/main.py`
  of this checkout (path and sha256) that was tested.
- Only while `serve_with_mock.py` runs (it writes the file at start): `cat <run>/urls.txt` — the
  gateway and mock URLs of the instance you started. `smoke.py` does not write `urls.txt`.

## Drive

- Whole test suite (mock only, no model): `python -m pytest tests -q`
- Gateway regression through the mock: `python -m pytest tests/test_regression.py -v`
- Mock behaviour (hold/release/disconnect): `python -m pytest tests/test_mock_llama.py -v`
- With `serve_with_mock.py` running, in another terminal (put a non-revoked key from
  `<run>/api_keys.json` in place of `<your key>`):
  - 200: `curl -s -H "X-API-Key: <your key>" -H "Content-Type: application/json" -d '{"messages":[{"role":"user","content":"hello"}],"max_tokens":16}' http://127.0.0.1:8000/v1/chat`
    (add `"stream":true` and `curl -N` for SSE).
  - 401 `{"error":"invalid_api_key"}`: `curl -s -i -H "X-API-Key: wrong" -H "Content-Type: application/json" -d '{"messages":[{"role":"user","content":"hello"}],"max_tokens":16}' http://127.0.0.1:8000/v1/chat`
  - Disconnect: start the server with `--hold-after 2`, run the stream curl above with
    `--max-time 2` (curl hangs up, `Exit code 28`), then `curl -s http://127.0.0.1:8000/debug/config`
    shows `"busy":0` and `cat <run>/mock_counters.json` shows `upstream_disconnects` 1
    (details in `features/disconnect-release.md`).
  - 400 `{"error":"context_overflow"}`: `curl -s -i -H "X-API-Key: <your key>" -H "Content-Type: application/json" -d '{"messages":[{"role":"user","content":"hello"}],"max_tokens":1000}' http://127.0.0.1:8000/v1/chat`
- Key check and limits tests: `python -m pytest tests/test_auth.py tests/test_input_limits.py tests/test_token_counter.py -v`
  (step by step in `docs/skills/verify-llm-architect/features/api-keys-and-limits.md`)

## Evidence

Text only (an HTTP API, nothing to screenshot): keep `<run>/smoke.txt` (requests and
responses), `<run>/urls.txt` when you used `serve_with_mock.py`, and pytest's printed summary
(add `--junitxml=<run>/<name>.xml` to keep it as a file). Everything goes inside `<run>`.

## Cleanup

`smoke.py` stops what it starts. `serve_with_mock.py` stops after `--seconds`, or at once when you run
`python3 docs/skills/verify-llm-architect/scripts/stop_server.py <run>` (same `<run>`), or on Ctrl-C.
Keep `<run>`.

## Helpers

- `docs/skills/verify-llm-architect/scripts/smoke.py <run>` — one-shot JSON + SSE + 401 + 400 (max_tokens 0/257/1000) + 200 (max_tokens 1/256) + body user_id ignored check, exit 0 on pass.
- `docs/skills/verify-llm-architect/scripts/serve_with_mock.py <run> [--port 8000] [--seconds 120] [--hold-after N]` — serve mock + gateway for curl; `--hold-after N` makes the mock send N tokens then hold (0 = before the first token) so a client can hang up mid-answer; keeps the mock counters in `<run>/mock_counters.json`.
- `docs/skills/verify-llm-architect/scripts/stop_server.py <run>` — creates `<run>/stop` so a running `serve_with_mock.py <run>` stops now; prints `asked the server in ... to stop`.
