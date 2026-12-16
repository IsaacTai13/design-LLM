# Model too slow (504 timeout) versus model broken (502 upstream)

## Sub-features

- The model sends no first token within `INFERENCE_READ_TIMEOUT_S` seconds (default 300):
  - `"stream": false` → HTTP 504, Content-Type `application/json`, body exactly `{"error":"timeout"}`.
  - `"stream": true` → HTTP 200 SSE; the only error event is exactly `{"type":"error","error":"timeout"}`, no `delta`, then a `done` event. Streams never get HTTP 504.
- Every other model failure is 502 upstream, in the teacher's format: JSON `{"error":"upstream","detail":...}` with HTTP 502; SSE `{"type":"error","error":"upstream","status":502,"detail":...}` followed by `done`. This covers: model not reachable (nothing listening at `INFERENCE_URL`), connection reset mid-answer, the model answering any non-200 status (400, 500, 503 …), the model stalling after the first token, and, with `TOKEN_COUNTER=llama`, `/tokenize` not reachable.
- A model 400 is never reported as `context_overflow` (Person A's service retries once only on `context_overflow`).
- 503 `{"error":"overloaded"}` means only "busy" (see `queue-limit.md`); no model failure produces 503.
- After a 504 or 502 the slot is freed and the key's whole reservation is given back: `/debug/config` shows `busy` 0 and the next request gets 200.

## How to get to it (user POV)

Person A's service (or the TA's load test) calls `POST /v1/chat`. A 504 / SSE `timeout` tells them the model was too slow to start and the user may resend; a 502 / SSE `upstream` tells them the model side is broken; neither is mixed up with 503 "busy".

## Driving it

Preconditions: packages from `requirements-dev.txt` installed; see `docs/skills/verify-llm-architect/SKILL.md` `## Launch` and run its `## Doctor` first. No model is needed: the tests use the project's mock llama-server, whose `MockControl` fields make it fail on purpose (`mode = "hold"` holds the reply until released, `hold_after_tokens` stalls after that many tokens, `fail_status` answers that HTTP status, `break_next` drops the connection). The tests set `INFERENCE_READ_TIMEOUT_S=1` so a held reply times out after one second. Type a literal folder for `<run>` (e.g. `.verify-runs/run-1`).

- Run the error-code scenarios: `python -m pytest tests/test_error_codes.py -v --junitxml=<run>/test_error_codes.xml` — all pass (16 cases); the printed lines are your evidence:
  - `test_error_code_table`: exactly 5 codes `invalid_api_key` 401, `context_overflow` 400, `rate_limited` 429, `overloaded` 503, `timeout` 504; the timeout body is `{"error":"timeout"}`.
  - `test_timeout_before_first_token_json`: `/debug/config` shows `inference_read_timeout_s` 1 and a free slot; the mock holds (`mode = "hold"`) → 504, JSON, body exactly `{"error":"timeout"}`.
  - `test_timeout_before_first_token_sse`: same with `"stream": true` → 200, the only error event is `{"type":"error","error":"timeout"}`, no delta, `done` last.
  - `test_timeout_releases_slot`: after the 504, `busy` and the key's used quota are 0; the next normal request gets 200.
  - `test_stall_mid_stream_is_upstream`: `hold_after_tokens = 1` → stream events are `delta`, `error` (upstream, status 502), `done`; no timeout event. JSON gets 502 upstream.
  - `test_upstream_failures_are_502[...]`: `break_next` (reset mid-answer), `fail_status = 500`, `fail_status = 503`, each JSON and stream → 502 `{"error":"upstream",...}` / SSE error upstream status 502, never 503.
  - `test_upstream_400_is_not_context_overflow`: `fail_status = 400` → 502 upstream in both forms, no `context_overflow`.
  - `test_unreachable_upstream_is_502[estimate|llama]`: `INFERENCE_URL` points at a port nobody listens on → 502 upstream (JSON and SSE); with `TOKEN_COUNTER=llama` the failing `/tokenize` also gives 502 JSON.
  - `test_conversation_retries_once`: Person A's service still retries only on `context_overflow` (`and not retried`).
- Busy is still only 503: `python -m pytest tests/test_queue.py -v -k ninth --junitxml=<run>/test_queue_ninth.xml` — passes; with 4 busy and 4 queued, the 9th gets 503 `overloaded` and none of the 8 others gets 502, 504 or `timeout`.

## Gotchas

- 504 is decided by whether the first token (answer or thinking) arrived, not by how long the whole answer takes: a stall after the first token is 502 upstream.
- Connecting to the model has its own 2 s connect timeout; a connect timeout is "unreachable" (502), not 504.
- `detail` texts are for logs and people; clients decide by `error` (and `status` in SSE).

## Code

`services/gateway/main.py`: `ErrorCode`, `error_response`, `UpstreamFailure`, `UpstreamError`, `classify_upstream`, `UPSTREAM_RENDER`, `upstream_json`, `upstream_event`, `generate`, `make_llama_counter`, `chat`, `stream_events`. Tests: `tests/test_error_codes.py`; mock switches in `tests/mock_llama/control.py`.
