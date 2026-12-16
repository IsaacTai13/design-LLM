# Client hang-up frees the slot and unused quota

## Sub-features

- When a client disconnects mid-answer, the gateway cancels its request to the model at once: the mock counts it in `upstream_disconnects` (and not in `completed`).
- The slot is freed: `busy` in `GET /debug/config` goes back to 0.
- Settlement: the key is charged input estimate + tokens received from the model before the hang-up (0 if none arrived); the rest of the reservation goes back.
- Works for `"stream": true` (also when the client leaves before the first token) and for plain JSON requests (the gateway checks every 0.1 s whether the client is still connected while it waits for the model).
- The next normal request gets 200 and is charged as usual.
- JSON 200 replies have exactly `text`, `blocked`, `output_tokens`, `thinking_tokens`, `ttft_ms`, `total_ms`, `tokens_per_second`; SSE replies are `text/event-stream` with `delta` events, then one `done` (same stats), or an `error` event when the model fails.

## How to get to it (user POV)

Person A's service, a browser tab or an Artillery client sends `POST /v1/chat` and closes the connection before the answer is complete (user closed the page, client timeout). Nothing is returned to it; the gateway's capacity is available again right away.

## Driving it

Preconditions: packages from `requirements-dev.txt` installed; see `docs/skills/verify-llm-architect/SKILL.md` `## Launch`. Type a literal folder for `<run>` (e.g. `.verify-runs/run-1`).

- Automated (mock only): `python -m pytest tests/test_disconnect.py tests/test_response_format.py tests/test_debug_config.py -v --junitxml=<run>/disconnect.xml` — all pass:
  - `test_stream_disconnect`: input counted as 7, `max_tokens` 64; the mock sends 5 tokens and holds; the client reads 5 `delta` events and hangs up → mock `upstream_disconnects` 1, `busy` 0, key usage 7 + 5 = 12; a second stream hung up before any token adds only 7; then a normal request gets 200 and is charged 7 + 4.
  - `test_nonstream_disconnect`: the mock holds with 0 tokens, the JSON client hangs up → `upstream_disconnects` 1, `completed` 0, `busy` 0, usage 7; the next request gets 200.
  - `test_json_schema`, `test_sse_schema`: the reply fields above; the mock answering 500 gives an SSE `error` event and no `delta`.
  - `tests/test_debug_config.py`: `/debug/config` shows the settings and live `busy`/`queued` and no raw key.
- Manual, step 1 (starts a server whose mock sends 2 tokens and then holds; leave it running): `python3 docs/skills/verify-llm-architect/scripts/serve_with_mock.py <run> --seconds 120 --hold-after 2`
- Manual, step 2 (hang up after 2 s; put a non-revoked key from `<run>/api_keys.json` in place of `<your key>`): `curl -s -N --max-time 2 -H "X-API-Key: <your key>" -H "Content-Type: application/json" -d '{"messages":[{"role":"user","content":"hello"}],"max_tokens":16,"stream":true}' http://127.0.0.1:8000/v1/chat` — prints two `delta` events, then curl gives up (`Exit code 28`), which closes the connection. Drop `"stream":true` and `-N` to try the JSON case (prints nothing, also exit 28).
- Manual, step 3: `curl -s http://127.0.0.1:8000/debug/config` → `"busy":0,"queued":0`.
- Manual, step 4: `cat <run>/mock_counters.json` → `upstream_disconnects` is the number of hang-ups so far, `in_flight` 0, `completed` 0.
- Manual, step 5: `python3 docs/skills/verify-llm-architect/scripts/stop_server.py <run>`.

## Gotchas

- In the JSON case the hang-up is noticed by polling, so the slot can stay busy for up to about 0.1 s after the client leaves.
- Thinking tokens (`reasoning_content`) are not counted in the charge for a hang-up; only answer tokens are.
- The gateway logs status 499 for a JSON request whose client left; the client never sees it.

## Code

`services/gateway/main.py`: `run_unless_disconnected`, `collect`, `ClientDisconnected` (JSON case), `stream_events` and `Ticket.wrap` (stream case), `Ticket.close` (settlement by `Outcome.CLIENT_DISCONNECTED`), `debug_config`. Tests: `tests/test_disconnect.py`, `tests/test_response_format.py`, `tests/test_debug_config.py`.
