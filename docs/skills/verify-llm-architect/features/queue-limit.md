# Slot and queue limit (503 overloaded)

## Sub-features

- At most `GATEWAY_SLOTS` requests (default 4) go to the model at the same time.
- When every slot is busy, up to `MAX_QUEUE` more requests (default 4) wait for a slot, each for at most `QUEUE_WAIT_MS` milliseconds (default 500).
- When the slots and the queue are both full, the next request gets HTTP 503 with body exactly `{"error":"overloaded"}` (JSON) at once, well within 1 second.
- A queued request that gets no slot within `QUEUE_WAIT_MS` also gets 503 `{"error":"overloaded"}` (within 1 second with the default 500 ms).
- A rejected request never reaches the model and its quota reservation is given back in full (the key's usage is the same as before it was sent).
- `"stream": true` requests wait in the queue before any response header is sent: a rejected stream gets the same JSON 503 (not 200 with SSE); a queued stream gets `200 text/event-stream` only once it has a slot.
- When the model answers with an error or breaks off mid-answer, the slot is freed and the whole reservation is given back; later requests work normally.
- The three settings are env vars read once at startup (`load_settings()`). `GET /debug/config` shows `gateway_slots`, `max_queue`, `queue_wait_ms` and the live `busy` and `queued` counts.

## How to get to it (user POV)

Person A's service or the TA's Artillery run sends `POST /v1/chat` with its `X-API-Key`. Under heavy load some requests get `503 {"error":"overloaded"}` within a second instead of waiting until a timeout; the client can retry later. Requests that got a slot or a queue place finish with 200.

## Driving it

Preconditions: packages from `requirements-dev.txt` installed; see `docs/skills/verify-llm-architect/SKILL.md` `## Launch` and run its `## Doctor` first. Evidence is text only. Type a literal folder for `<run>` (e.g. `.verify-runs/run-1`); every output below is saved inside it.

- Queue scenarios (the mock holds every answer until the test releases it; no model, no sleeping; the test keys get a quota of 1,000,000 tokens per minute so none of these requests is stopped by 429 first): `python -m pytest tests/test_queue.py -v --junitxml=<run>/test_queue.xml` — all 7 pass (pytest's printed lines are your evidence; the XML file keeps the same result inside `<run>`):
  - `test_ninth_request_rejected_fast`: `QUEUE_WAIT_MS` 30000, 8 requests held → gateway busy 4 and queued 4, mock `in_flight` 4, none of the 8 rejected; the 9th gets 503 `{"error":"overloaded"}` (JSON) in under 1.0 s and never reaches the mock; after release all 8 get 200, busy and queued go back to 0 and the next normal request gets 200.
  - `test_queue_wait_timeout`: default 500 ms; 4 requests fill the slots, the 5th waits about 500 ms (0.3–1.0 s) then gets 503 `overloaded`.
  - `test_queue_settings_follow_env`: `GATEWAY_SLOTS=2`, `MAX_QUEUE=1`, `QUEUE_WAIT_MS=30000` are read by `load_settings()`; the gateway then holds 2 busy, 1 queued, and the 4th gets 503.
  - `test_rejected_503_not_charged`: a JSON 503 and a stream 503 (slots and queue full) leave the key's quota usage exactly as before.
  - `test_upstream_error_restores_state`: two cases, each for JSON and stream: (a) the mock answers HTTP 500, (b) the mock sends one token and then breaks the connection mid-answer. After each, the JSON request gets 502 `upstream` (not `overloaded`; see `upstream-errors.md`) and the stream gets an SSE `error` event; the key's usage is back to what it was before, busy is 0, and the next request gets 200.
  - `test_stream_no_200_before_admission`: with the slots full and the queue full, a `"stream": true` request rejected in the queue gets HTTP 503 with Content-Type `application/json` and body `{"error":"overloaded"}` (no SSE `data:`); a stream waiting in the queue gets no response headers until a slot frees, then `200 text/event-stream` ending with a `done` event.
  - `test_single_release_point`: in `services/gateway/main.py` the slot `.release(`, `ledger.settle(` and `ledger.refund_all(` calls exist only in `Ticket.close`. A `Ticket` is the admission context manager: the request handler uses it as `async with ticket` (JSON) or `ticket.wrap(...)` (stream), and both call `close()` from a `finally`, so a queue rejection, a queue timeout, an upstream error and a cancelled request all leave through this one exit.
- Whole suite (nothing else broke): `python -m pytest tests -q --junitxml=<run>/all_tests.xml` — exit 0 (one skip, `test_manifest_matches_source`, when the teacher folder is absent).
- Settings check, step 1 (starts a server; leave it running): `python3 docs/skills/verify-llm-architect/scripts/serve_with_mock.py <run> --seconds 120` — prints `gateway http://127.0.0.1:8000 mock ...`.
- Settings check, step 2: `curl -s -o <run>/debug_config.json http://127.0.0.1:8000/debug/config`, then `cat <run>/debug_config.json` → contains `"busy":0,"queued":0,"gateway_slots":4,"max_queue":4,"queue_wait_ms":500` (unless those env vars were set when starting).
- Settings check, step 3 (stop the server now instead of waiting out `--seconds`): `python3 docs/skills/verify-llm-architect/scripts/stop_server.py <run>` — the server from step 1 prints `stopped` within about a second.

## Gotchas

- Slots and queue live in the gateway's memory; only one gateway process with one worker is supported (two would each allow 4 + 4).
- Quota is reserved before queueing, so a key near its quota gets 429 before it would get 503.
- `MAX_QUEUE=0` means no queue: when every slot is busy the next request gets 503 at once.
- A client that hangs up frees its slot at once and is charged input + tokens received; see `disconnect-release.md`.

## Code

`services/gateway/main.py`: `Settings.gateway_slots` / `max_queue` / `queue_wait_ms`, `load_settings`, `Admission` (`acquire`, `snapshot`), `Ticket` (`close`, `__aenter__`/`__aexit__`, `wrap`), `Outcome`, `Overloaded`, `chat`, `stream_events`, `debug_config`. Tests: `tests/test_queue.py`; the mock's `break_next` switch (break mid-answer) is in `tests/mock_llama/`.
