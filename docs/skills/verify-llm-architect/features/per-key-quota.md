# Per-key token quota (429 rate_limited)

## Sub-features

- Every API key has a token quota per 60-second fixed window (window start = `floor(now/60)*60`; the whole window resets at once, it does not slide).
- Default quota: 10,000 tokens per minute, set with the env var `QUOTA_TOKENS_PER_MIN` (read once at startup). A key's own `tokens_per_minute` in the key file (`API_KEYS_FILE`) overrides it.
- Before a request goes to the model the gateway reserves `max_tokens + input tokens`. If the key has too little left → HTTP 429, body exactly `{"error":"rate_limited"}` (JSON, also for `"stream": true`), and the model gets no request.
- After the answer the charge becomes `input tokens + actual output tokens`; the rest goes back at once. If the model fails, the whole reservation goes back. A reservation from an earlier window never touches the new window.
- Requests rejected with 401 (key) or 400 (`max_tokens`, input size) are checked first and never use quota.
- Quota belongs to the key in `X-API-Key`; `user_id` in the body changes nothing. One key at its limit does not slow or block other keys.

## How to get to it (user POV)

Person A's service or the TA's Artillery run sends `POST /v1/chat` with its `X-API-Key`. When it sends too much within one minute it gets 429 `rate_limited` and can retry in the next minute; other keys keep getting 200.

## Driving it

Preconditions: packages from `requirements-dev.txt` installed; see `docs/skills/verify-llm-architect/SKILL.md` `## Launch` and run its `## Doctor` first. Evidence is text only: keep the pytest output.

- Quota scenarios (quota 300, fake counter = 20 input tokens, fake clock; no model, no waiting): `python -m pytest tests/test_quota.py -v` — all pass:
  - `test_concurrent_two_only_one_passes`: two `max_tokens` 256 requests from one key at once (276 each) → one reaches the mock, the other gets 429 `rate_limited` right away.
  - `test_refund_difference` (JSON and stream): `max_tokens` 150 with a 50-token answer leaves 70 used, so the next 150 gets 200.
  - `test_window_reset`: after 220 used, `max_tokens` 256 → 429; clock + 60 s → 200.
  - `test_other_key_unaffected`: alice gets 429 while her request is held; bob's request still reaches the mock and gets 200.
  - `test_rejected_requests_not_charged`: 401 and 400 requests leave every key's usage unchanged.
  - `test_body_user_id_does_not_move_quota`: alice's key with body `user_id` "bob" is charged to alice; bob still gets 200.
  - `test_default_quota_and_env_override`: no `QUOTA_TOKENS_PER_MIN` → 10000; set to 300 → 300.
- Manual: run `python3 docs/skills/verify-llm-architect/scripts/serve_with_mock.py <run> --seconds 120` once (type a literal folder for `<run>`, e.g. `.verify-runs/run-1`); it creates `<run>/api_keys.json`. Stop it, add `"tokens_per_minute": 100` to one non-revoked key in that file, and start it again. With that key, the 200 `curl` from `SKILL.md` `## Drive` with `"max_tokens":256` gives `429 {"error":"rate_limited"}` (256 + input is more than 100), and with `"max_tokens":16` gives 200. `curl -s http://127.0.0.1:8000/debug/config` shows `quota_tokens_per_min` (10000 unless `QUOTA_TOKENS_PER_MIN` was set when starting).

## Gotchas

- Usage lives in the gateway's memory: a restart clears it, and two gateway processes would each keep their own count (only one is supported).
- The reservation uses the worst case (`max_tokens`), so a key near its limit can get 429 for a request that would have used less.
- Windows follow the wall clock minute, so a key that used everything at :59 is served again at :00.
- A streaming client that hangs up is charged for the tokens counted so far.

## Code

`services/gateway/main.py`: `Settings.quota_tokens_per_min`, `load_settings`, `QuotaLedger` (`reserve`, `settle`, `refund_all`, `used`), `QuotaRateLimiter`, `Ticket.close` (the one place quota is settled), `build_state(clock=..., count_tokens=...)`, `chat`, `stream_events`. Tests: `tests/test_quota.py`.
