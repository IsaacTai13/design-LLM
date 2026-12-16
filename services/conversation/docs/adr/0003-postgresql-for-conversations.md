# ADR 0003: PostgreSQL for conversations and messages

- Status: Accepted (2026-12-15)
- Owner: Person A (conversation service)
- Code: `app/db.py` (schema), `app/repository.py` (all SQL)

## Context

Spec A2: conversations must survive a page refresh and a service restart. Failed or
interrupted answers must be stored but must **not** be used as history.

What the data and the access patterns look like:

- Two related tables: a conversation has many messages, in a strict order.
- Reads: "my conversations, newest first" and "all messages of one conversation, in order".
- Writes that must be all-or-nothing: one question = a user message + a pending
  answer, written together.
- Retries: the browser may send the same question twice (network retry, Retry button).
  It must not create duplicate messages (`client_msg_id`).
- Two requests for the same conversation at the same moment must not get the same
  message number.

## Options

| Option | Pros | Cons |
|---|---|---|
| Keep in memory | Zero setup | Lost on restart (fails A2); does not work with more than one container |
| DynamoDB | Managed, scales without limits, pay per request | No joins; ordering and uniqueness rules must be designed by hand into keys; transactions are more limited; new for this course |
| **PostgreSQL** | Ordering, foreign keys, unique constraints, and transactions built in; RDS on AWS; local Docker for tests | One database server to run and pay for; scaling writes needs more work later |

## Decision

Use **PostgreSQL** (Docker locally, RDS on AWS), with the rules in the schema itself:

- `messages.conversation_id ... ON DELETE CASCADE`: deleting a conversation deletes its messages.
- `UNIQUE (conversation_id, seq)`: two messages can never share a position.
- `UNIQUE (conversation_id, client_msg_id)`: the same question cannot be stored twice.
- `CHECK` on `role` and `status` (`complete`, `pending`, `incomplete`, `failed`, `blocked`).
- `SELECT ... FOR UPDATE` on the conversation row while a new turn is written, so two
  requests for the same conversation take turns.
- Index `conversations_by_user (user_id, updated_at DESC)` for the sidebar list.
- Schema creation runs under an advisory lock, so several containers starting at once
  do not race.

## Consequences

Gains:

- The database itself refuses bad states (duplicates, orphans, unknown statuses), not
  only the Python code.
- Retries are safe: a repeated `client_msg_id` replays the saved answer instead of
  asking the model again.
- History selection is one query: only `complete` answers are used, so failed or
  stopped answers never leak into the next prompt.
- A restart marks any `pending` answer as `incomplete` (`server_restart`) instead of
  leaving it stuck.

Costs:

- An RDS instance must be part of the deployment (CDK, security group, password in
  Secrets Manager) and costs money while it runs.
- Write throughput is limited by one primary. Fine for this project (chat writes are
  tiny compared with model time); at large scale, partition by `user_id` or move
  messages to a key-value store.
