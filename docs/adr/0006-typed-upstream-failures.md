# 0006 Typed upstream failures: 504 timeout only before the first token, everything else 502

## Status
Accepted

## Context
The teacher's gateway passed llama-server's own status (or 503 / 504 / 502 picked per httpx
exception) straight to the client. So a model that could not be reached answered 503, the same
code as "every slot is busy", and an upstream 400 looked like our own 400 `context_overflow`,
which Person A's conversation service retries. Shared-Specification.md section 4 now says:
503 only for overloaded, 504 `timeout` only when no first token arrived in time (streams get an
SSE `{"type":"error","error":"timeout"}` instead), and every other model failure is 502
`upstream` in the teacher's format. The same failure must give the same code in JSON and SSE,
and the tokenize call (made before any slot is taken) must follow the same rule.

## Decision
- `services/gateway/main.py` gains an upstream section: `UpstreamFailure` (UNREACHABLE,
  TIMEOUT_BEFORE_FIRST_TOKEN, BROKEN, BAD_STATUS) and `UpstreamError(kind, message,
  upstream_status)`.
- `classify_upstream(exc, first_token_seen=..., upstream_status=...)` is called once, in the
  `except` where the httpx error is caught (`generate()` and the llama `/tokenize` counter).
  Read/write timeouts before the first token are TIMEOUT_BEFORE_FIRST_TOKEN; connect and pool
  timeouts are UNREACHABLE; a timeout after the first token is BROKEN. `/tokenize` never waits
  for a model token, so it classifies with `first_token_seen=True` and its timeouts are 502.
- `UPSTREAM_RENDER` maps each kind to the client status plus a JSON and an SSE renderer;
  `upstream_json` / `upstream_event` are the only way the handlers render an upstream error.
  The timeout row uses `error_response(ErrorCode.TIMEOUT)`; all other rows are 502. The status
  llama-server sent is kept only for `detail` and logs.
- `ErrorCode` gets its fifth member `TIMEOUT` (504). Settlement is unchanged: every upstream
  failure leaves the ticket at `UPSTREAM_FAILED`, so `Ticket.close` (ADR 0004) frees the slot
  and refunds the whole reservation.

```mermaid
flowchart LR
  E[httpx error / non-200] --> C[classify_upstream] --> K[UpstreamError.kind]
  K --> R[UPSTREAM_RENDER]
  R --> J[upstream_json: 504 timeout / 502 upstream]
  R --> S[upstream_event: SSE timeout / SSE upstream 502]
```

## Alternatives
- Add Outcome rows (UPSTREAM_TIMEOUT, UPSTREAM_BROKEN) and let the ticket render the error:
  three code sites would set the kind, the tokenize path (no ticket yet) would need its own
  mapping, and the admission code would start rendering HTTP.

## Consequences
- 503 can now only come from the overloaded branch; load-test reports can count 503, 504 and
  502 separately.
- A slow-starting model on a non-streaming request is cut off after `INFERENCE_READ_TIMEOUT_S`
  with 504; a stall after the first token is reported as 502, not as a timeout.
