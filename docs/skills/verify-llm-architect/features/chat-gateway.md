# Chat through the gateway with the mock model

## Sub-features

- JSON reply with `text, blocked, output_tokens, thinking_tokens, ttft_ms, total_ms, tokens_per_second`.
- SSE reply: `type=delta` events, ending with `type=done`.
- `/debug/slots` returns the upstream `/slots` JSON; `/debug/config` shows `safety_mode` and `inference_read_timeout_s`.

## How to get to it (user POV)

A client (Person A's service, the TA's Artillery run) sends `POST /v1/chat` with an `X-API-Key` header.

## Driving it

Preconditions: packages from `requirements-dev.txt` installed; see `docs/skills/verify-llm-architect/SKILL.md` `## Launch`.

- Run the one-shot check: `python3 docs/skills/verify-llm-architect/scripts/smoke.py <run>` (type a literal folder for `<run>`, e.g. `.verify-runs/run-1`) — prints both responses and `RESULT PASS`; `<run>/smoke.txt` holds them.
- Run the regression tests: `python -m pytest tests/test_regression.py -v` — `test_json_fields`, `test_sse_events`, `test_debug_slots`, `test_debug_config` pass.

## Gotchas

- Requests need a valid `X-API-Key` (see [api-keys-and-limits.md](api-keys-and-limits.md)).
- The gateway reads env vars at import time; the helpers load a fresh copy after setting them.
- The mock holds every completion until `release(n)` unless `mode = "auto"`.

## Code

`services/gateway/main.py` (teacher's, extended with the key check), `tests/mock_llama/`, `tests/gateway_server.py`, `tests/fixtures_plugin.py` (the fixtures; `tests/conftest.py` re-exports them, and test modules load them with `pytest_plugins` so they work even under `pytest --noconftest`).
