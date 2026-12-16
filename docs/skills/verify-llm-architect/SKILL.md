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
- Not available yet: API key checks (401), max_tokens/input limits (400), per-key quota
  (429), queue limit (503). Today the gateway is the teacher's W12 code, unchanged; it
  ignores `X-API-Key`. The header is already sent everywhere so later features need no
  new commands.

## Launch

From the repository root, with the packages in `requirements-dev.txt` installed:

1. `python3 docs/skills/verify-design-llm/scripts/smoke.py <run>` — starts the mock and the
   gateway on free ports, sends one JSON and one SSE chat with `X-API-Key`, writes
   `<run>/smoke.txt`, stops both. Type a literal folder for `<run>`, e.g. `.verify-runs/run-1`.
2. For manual driving: `python3 docs/skills/verify-design-llm/scripts/serve_with_mock.py <run> --seconds 120`
   (gateway on `http://127.0.0.1:8000`, mock replies at once; URLs in `<run>/urls.txt`).

## Doctor

- `python -m pytest tests/test_skeleton.py -q` — the teacher files are the right, unmodified
  copies (SHA-256 manifest `tests/fixtures/w12_manifest.json`) and the layout is complete.
- `cat <run>/urls.txt` — the running instance is the one you started.

## Drive

- Whole test suite (mock only, no model): `python -m pytest tests -q`
- Gateway regression through the mock: `python -m pytest tests/test_regression.py -v`
- Mock behaviour (hold/release/disconnect): `python -m pytest tests/test_mock_llama.py -v`
- With `serve_with_mock.py` running, in another terminal (put your own key value in place of `<your key>`):
  `curl -s -H "X-API-Key: <your key>" -H "Content-Type: application/json" -d '{"messages":[{"role":"user","content":"hello"}],"max_tokens":16}' http://127.0.0.1:8000/v1/chat`
  and with `"stream":true` for SSE (`curl -N ...`).

## Evidence

Keep `<run>/smoke.txt` (requests and responses), `<run>/urls.txt`, and pytest's printed
summary. Everything goes inside `<run>`.

## Cleanup

`smoke.py` stops what it starts. `serve_with_mock.py` stops after `--seconds` (or Ctrl-C).
Keep `<run>`.

## Helpers

- `docs/skills/verify-design-llm/scripts/smoke.py <run>` — one-shot JSON + SSE check, exit 0 on pass.
- `docs/skills/verify-design-llm/scripts/serve_with_mock.py <run> [--port 8000] [--seconds 120]` — serve mock + gateway for curl.
