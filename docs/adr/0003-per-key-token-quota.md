# 0003 Per-key token quota with reserve-then-settle in fixed 60 s windows

## Status
Accepted

## Context
Shared-Specification.md asks for 429 `rate_limited` when one API key uses too many tokens, while
other keys keep working. The real output size is only known after the model answers, but the
decision must be made before the request takes a model slot; two concurrent long requests from
one key must not both get in. Tests must be able to drive time and token counts without a model
or sleeping. Only one gateway process is supported (no shared store).

## Decision
- `QuotaLedger` in `services/gateway/main.py` is the only writer of per-key usage. It keeps one
  `QuotaWindow` per `key_id` (from the `X-API-Key` header only; body `user_id` is never used).
- Fixed windows: `window_start = floor(clock()/60)*60`. Limit = the key's `tokens_per_minute`,
  else `Settings.quota_tokens_per_min` (env `QUOTA_TOKENS_PER_MIN`, default 10000, read only in
  `load_settings()`).
- `reserve(identity, max_tokens, input_tokens)` adds `max_tokens + input_tokens` atomically (a
  lock) or raises `RateLimited` → `error_response(RATE_LIMITED)` → 429. It runs after the key,
  `max_tokens` and input checks, so 401/400 never touch the ledger.
- After the request, `settle(identity, reservation, output_tokens)` charges `input + output` and
  gives back the rest; `refund_all` gives everything back (upstream failure, input safety block).
  Both do nothing if the reservation's window has ended, so they never change a new window.
- (Superseded by ADR 0004: both calls now live only in `Ticket.close()`.) Both calls lived only in `close_reservation()`, called from `finally` blocks in `chat()` (JSON)
  and `stream_events()` (SSE), so the queue feature can move it whole into its ticket close.
- The clock and the token counter are parameters of `build_state()`. The default clock is now
  `time.time` (was `time.monotonic`) so windows line up with wall-clock minutes.

```mermaid
flowchart LR
  K[key / max_tokens / input checks] --> R{ledger.reserve}
  R -->|not enough| E429[429 rate_limited]
  R --> U[upstream] --> C[close_reservation in finally]
  C -->|ok| S[settle: input + output]
  C -->|failed| F[refund_all]
```

## Alternatives
- Sliding window or token bucket: smoother, but harder to explain and to test with a fake clock;
  the plan fixed a 60 s fixed window.
- Charge only after the answer: two concurrent long requests from one key would both pass.
- Redis or another shared store: out of scope (one gateway process).

## Consequences
- Reserving the worst case can reject a request that would have fit.
- A key can use up to twice its quota across a window boundary (end of one minute, start of next).
- Usage is lost on restart. A streaming client that disconnects is charged for tokens counted so
  far; a stream that never starts keeps its reservation until the window ends.
