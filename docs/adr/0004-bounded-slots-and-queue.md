# 0004 Bounded slots and queue with one release point (Ticket.close)

## Status
Accepted (supersedes the `close_reservation()` part of ADR 0003)

## Context
Shared-Specification.md asks for 4 model slots, at most 4 more requests waiting, a wait of at
most 500 ms, and 503 `overloaded` within 1 second when the gateway is full. The teacher's
gateway let every request through, so under load requests waited until they timed out. Every
admitted request must free its slot and settle its quota exactly once, whatever ends it
(success, upstream error, mid-stream break, client hang-up), and a rejected request must not
change the quota. For `"stream": true` the decision has to be made before any SSE header is
sent, or a rejection would look like `200 text/event-stream`. One gateway process only (N4).

## Decision
- `Admission` in `services/gateway/main.py` owns an `asyncio.Semaphore(GATEWAY_SLOTS)` and the
  `busy` / `queued` counts. `acquire(identity, reservation)` takes a free slot at once; when
  none is free it rejects with `Overloaded("queue_full")` if `MAX_QUEUE` requests already wait,
  otherwise waits up to `QUEUE_WAIT_MS` (`asyncio.wait_for`) and then rejects with
  `Overloaded("queue_timeout")`. `chat()` maps `Overloaded` through `error_response(OVERLOADED)`.
- `acquire` returns a `Ticket`. Handler code only sets `outcome`, `tokens_received` and
  `output_tokens`; `Ticket.close()` is the only code that calls `ledger.settle`,
  `ledger.refund_all` and the semaphore's `release`. It settles by the `Outcome` table
  (COMPLETED → settle(output), CLIENT_DISCONNECTED → settle(tokens_received), everything
  else, including the default UPSTREAM_FAILED and queue rejections → refund_all) and is
  idempotent. A rejected ticket is closed inside `acquire` before `Overloaded` is raised.
- JSON requests use `async with ticket:`; streams use `ticket.wrap(stream_events(...))`, whose
  `finally` closes the ticket. `acquire` finishes before the `StreamingResponse` is built.
- Pipeline order: key → `max_tokens` → input size → input safety → quota reserve → acquire.
  Input safety moved before the quota so a blocked input reserves nothing.
- Upstream read errors other than connect/timeout (e.g. a connection reset mid-stream) become
  `UpstreamError(502)`, so they follow the teacher's error paths and refund.
- `GATEWAY_SLOTS`, `MAX_QUEUE`, `QUEUE_WAIT_MS` are read only in `load_settings()`.

```mermaid
flowchart LR
  R[reserve quota] --> A{slot free?}
  A -- yes --> T[Ticket holds slot] --> U[upstream] --> C[Ticket.close: settle/refund + release]
  A -- no --> Q{queue full?}
  Q -- yes --> X[close: refund] --> E[503 overloaded]
  Q -- no --> W[wait ≤ QUEUE_WAIT_MS] -- slot --> T
  W -- timeout --> X
```

## Alternatives
- Rely on llama-server's own queue: it has no bound or wait limit and cannot answer 503.
- Counters plus a hand-written waiter list instead of a semaphore: more code for the same
  behaviour.
- Settling in each handler's `finally` (the ADR 0003 helper): works, but slot and quota would
  be released in different places that can drift apart.

## Consequences
- State is in process memory; several gateway processes would each allow 4 + 4 (out of scope).
- A queued request holds its quota reservation while it waits, so a key near its limit gets
  429 rather than a queue place.
- The semaphore is not strictly FIFO across the fast path and waiters at the exact moment a
  slot frees; fairness between keys is not guaranteed.

## Addendum: noticing a client that hangs up

### Context
A client that leaves mid-answer must free its slot at once and pay only input + tokens it
received (`Outcome.CLIENT_DISCONNECTED`). For `"stream": true` Starlette notices the closed
connection while sending and cancels the generator, so `Ticket.wrap`'s `finally` closes the
upstream stream and the ticket (also before the first token: the cancel reaches the pending
upstream read). A JSON request sends nothing until the answer is complete, so nothing would
notice the hang-up until the model finished — the slot stayed busy for the whole answer.

### Decision
`chat()` runs the JSON collection (`collect`) as a task inside `run_unless_disconnected`, which
waits on it in 0.1 s steps (`DISCONNECT_POLL_S`) and checks `request.is_disconnected()` between
steps. When the client is gone it cancels the task (closing the upstream request), raises
`ClientDisconnected`, the handler sets `CLIENT_DISCONNECTED` and leaves `async with ticket`, so
settlement still happens only in `Ticket.close()`. Status 499 is logged, nothing is sent.

### Alternatives and cost
- A background watcher on the ASGI `receive` channel: same effect, but competes with Starlette
  for `receive` messages; polling the public `is_disconnected()` is simpler.
- Up to 0.1 s of extra busy time after a JSON client leaves, and one wake-up per 0.1 s per
  waiting JSON request. Thinking tokens are not part of `tokens_received`.
