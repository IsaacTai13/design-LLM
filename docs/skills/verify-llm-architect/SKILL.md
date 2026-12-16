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
- Load tests: `scripts/make_artillery_keys.py` writes `load-test/keys.csv` from `LOAD_TEST_API_KEYS`
  or `--keys-file`; both Artillery YAML files send `X-API-Key` from it; `scripts/measure_throughput.py`
  reads `MEASURE_API_KEY`. Steps in `docs/RUNBOOK.md`, details in `features/load-test-keys.md`.
- Open load test: with `OPEN_LOADTEST=true` a request without `X-API-Key` is served as `open-loadtest`; wrong keys stay 401 (`features/open-loadtest.md`).
- Cloud configuration is only made, never deployed, here: `cdk synth` (`features/cloud-deploy-config.md`). Deploying and measuring on AWS is done by hand from `docs/RUNBOOK.md` section 7.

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

## Launch the whole stack with docker compose (用 compose 啟動整套)

Gateway, Person A's conversation service (port 8001) and its PostgreSQL `db` (port 5433) start
together from the root `docker-compose.yml`. Both services read the same key file, mounted
read-only at `/run/keys/api_keys.json` from `./api_keys.json`. Needs Docker; the model server
runs natively on port 8080 as described at the top of `docker-compose.yml`.

1. Only if `api_keys.json` does not exist yet at the repository root (this overwrites it):
   copy the example: `python3 -c "import shutil; shutil.copyfile('api_keys.example.json', 'api_keys.json')"`,
   then replace each placeholder key in `api_keys.json` with your own long random value.
2. `docker compose up --build` — gateway on `http://127.0.0.1:8000`, conversation on
   `http://127.0.0.1:8001`. Without `./api_keys.json` compose refuses to start
   (`bind.create_host_path: false`); if the gateway is started with `API_KEYS_FILE` pointing at a
   missing file or a folder it exits at once with a message naming that path and
   `api_keys.example.json`.
3. Without Docker (or where a sandbox blocks `~/.docker`), check the wiring instead:
   `python -m pytest tests/test_compose.py -v -s` (includes `test_compose_smoke_with_mock`: the
   gateway with compose's own environment and a mock model) and
   `python3 docs/skills/verify-llm-architect/scripts/compose_check.py <run>` (prints the services,
   the missing-key-file error and `api_keys_loaded`, which must equal the non-revoked count in
   the example, 6). Launch's `smoke.py` is not needed for this. These prove the wiring, not the
   running containers: record that the Docker steps were not run.
4. Stop: `docker compose down` (add `-v` only if you also want to delete saved conversations).

Details: `docs/skills/verify-llm-architect/features/compose-stack.md`.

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

## Load test (壓測)

1. Keys: `python3 scripts/make_artillery_keys.py --keys-file api_keys.json` (takes the 4 `loadtest*`
   keys), or set `LOAD_TEST_API_KEYS` to your comma-separated keys and run
   `python3 scripts/make_artillery_keys.py`. Either writes `load-test/keys.csv` (git-ignored).
   Without a running stack, write into your run folder instead: add `--out <run>/keys.csv`.
2. With the stack running (`docker compose up --build`): `artillery run --target http://localhost:8000 load-test/load-test.yml`.
   Record 200, 429, 503 overloaded, 504 timeout and 502 upstream separately (`docs/RUNBOOK.md`).
3. Measure: set `MEASURE_API_KEY` to a non-revoked key, then
   `python3 scripts/measure_throughput.py --url http://localhost:8000 --slots 4`.
4. Without Docker or Artillery: `python -m pytest tests/test_load_test_keys.py tests/test_measure_key.py -v`.

## Evidence

Text only (an HTTP API, nothing to screenshot): keep `<run>/smoke.txt` (requests and
responses), `<run>/urls.txt` when you used `serve_with_mock.py`, and pytest's printed summary
(add `--junitxml=<run>/<name>.xml` to keep it as a file). Everything goes inside `<run>`.

## Cleanup

`smoke.py` stops what it starts. `serve_with_mock.py` stops after `--seconds`, or at once when you run
`python3 docs/skills/verify-llm-architect/scripts/stop_server.py <run>` (same `<run>`), or on Ctrl-C.
After the compose steps, run `docker compose down`. If you created `api_keys.json` at the
repository root yourself only for this check (it did not exist before), remove it:
`python3 -c "import os; os.remove('api_keys.json')"`; if it was already there, leave it (it holds
real keys). Keep `<run>`.

## Helpers

- `docs/skills/verify-llm-architect/scripts/smoke.py <run>` — one-shot JSON + SSE + 401 + 400 (max_tokens 0/257/1000) + 200 (max_tokens 1/256) + body user_id ignored check, exit 0 on pass.
- `docs/skills/verify-llm-architect/scripts/serve_with_mock.py <run> [--port 8000] [--seconds 120] [--hold-after N]` — serve mock + gateway for curl; `--hold-after N` makes the mock send N tokens then hold (0 = before the first token) so a client can hang up mid-answer; keeps the mock counters in `<run>/mock_counters.json`.
- `docs/skills/verify-llm-architect/scripts/compose_check.py <run>` — compose wiring as text evidence without Docker: services with their environment and volumes, the `MODIFIED_FILES` reasons, the gateway's error for a missing key file, and `api_keys_loaded` for a copy of `api_keys.example.json`; saved to `<run>/compose_check.txt`.
- `docs/skills/verify-llm-architect/scripts/run_logged.py <run> <name> -- <command ...>` — runs the command from the repository root, prints its output and appends the command line, its output and `exit code N` to `<run>/<name>.log`; returns the command's exit code (127 when it cannot start).
- `docs/skills/verify-llm-architect/scripts/docker_probe.py <run>` — read-only check that Docker can run here (program on PATH, `~/.docker` writable, `docker info` reaches a daemon); saves `<run>/docker_probe.txt`, last line `docker usable: yes` (exit 0) or `docker usable: no (<reason>)` (exit 1). Run it before copying `api_keys.json` for the compose steps.
- `docs/skills/verify-llm-architect/scripts/stop_server.py <run>` — creates `<run>/stop` so a running `serve_with_mock.py <run>` stops now; prints `asked the server in ... to stop`.
