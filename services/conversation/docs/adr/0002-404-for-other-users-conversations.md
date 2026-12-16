# ADR 0002: Answer 404 (not 403) for another user's conversation

- Status: Accepted (2026-12-15)
- Owner: Person A (conversation service)
- Code: `app/repository.py` (every query has `AND user_id = $2`), `app/main.py`,
  `tests/test_isolation.py`

## Context

Spec A1: user B must not read, write, or delete user A's conversations, even if B
knows the conversation id. Conversation ids appear in the browser, so a user can
copy one and try it with a different API key.

There are two separate questions:

1. **How do we enforce it?** (authorization)
2. **What do we answer** when someone asks for a conversation that is not theirs?

## Options

For enforcement:

| Option | Pros | Cons |
|---|---|---|
| Load the conversation, then compare its owner in Python | Easy to read | One forgotten check = data leak (IDOR) |
| **Put the owner in every SQL query** (`WHERE id = $1 AND user_id = $2`) | A query for someone else's row simply finds nothing; hard to forget | Every query needs the user id |

For the answer:

| Option | What the caller learns |
|---|---|
| 403 Forbidden | "This conversation **exists**, but it is not yours" |
| **404 Not Found** | "There is nothing here for you", the same as a random id |

## Decision

- Every query filters by the owner. The user id comes **only** from the verified
  `X-API-Key`; any `user_id` in a request body is ignored (spec section 2).
- Another user's conversation returns **404 `not_found`**, the same response as an id
  that does not exist.
- Conversation ids are random UUIDs (`uuid4`), not counters.
- All values are passed as parameters (`$1`, `$2`), never pasted into SQL text.

## Consequences

Gains:

- **No enumeration**: an attacker cannot tell "exists but not mine" from "does not
  exist", so guessing ids reveals nothing. With random UUIDs, guessing is also
  practically impossible.
- **Defense in depth**: random ids + owner check in SQL + same 404 for both cases.
- Fast: lookups use the primary key, and listing uses the index
  `conversations_by_user (user_id, updated_at DESC)`.
- Tested: `test_bob_cannot_touch_alices_conversation` checks read, write, and delete;
  confirmed again live against Person B's gateway.

Costs:

- A user who opens their own old link after being given a new key sees "not found"
  instead of "not yours". Acceptable: there is no account system to recover from.
- Every new query must remember the `user_id` condition. Mitigated by keeping all SQL
  in one file (`app/repository.py`) and by the isolation tests.
