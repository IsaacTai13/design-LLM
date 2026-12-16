"""Database connection and table definitions (PostgreSQL).

Two tables:

  conversations  one row per chat thread. Each one belongs to ONE user.
  messages       one row per message, kept in order by "seq" (1, 2, 3, ...).

Every question/answer is a pair of rows written together:
  seq = n      role = 'user'       the question
  seq = n + 1  role = 'assistant'  the answer

Message status (only "complete" answers are ever used as history):
  complete    finished normally
  pending     the model is still answering
  incomplete  stopped halfway (user pressed Stop, or the stream broke)
  failed      B returned an error before any answer text arrived
  blocked     the safety filter blocked it
"""
import asyncpg

SCHEMA = """
CREATE TABLE IF NOT EXISTS conversations (
    id          UUID PRIMARY KEY,
    user_id     TEXT NOT NULL,
    title       TEXT NOT NULL DEFAULT 'New chat',
    created_at  TIMESTAMPTZ NOT NULL DEFAULT now(),
    updated_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);

-- Speeds up "list my conversations, newest first".
CREATE INDEX IF NOT EXISTS conversations_by_user
    ON conversations (user_id, updated_at DESC);

CREATE TABLE IF NOT EXISTS messages (
    id               UUID PRIMARY KEY,
    -- ON DELETE CASCADE: deleting a conversation deletes its messages too.
    conversation_id  UUID NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
    seq              INT  NOT NULL,
    role             TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
    content          TEXT NOT NULL,
    status           TEXT NOT NULL
                     CHECK (status IN ('complete', 'pending', 'incomplete', 'failed', 'blocked')),
    error            TEXT,
    -- An id the browser makes up for each question. If the browser retries
    -- with the same id, we reuse the same rows instead of writing duplicates.
    client_msg_id    TEXT,
    created_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
    UNIQUE (conversation_id, seq),
    UNIQUE (conversation_id, client_msg_id)
);
"""


async def create_pool(dsn: str) -> asyncpg.Pool:
    """Open a pool of connections and make sure the tables exist.

    A pool keeps a few connections open and lends them out, so each request
    does not pay for opening a new connection.
    """
    pool = await asyncpg.create_pool(dsn, min_size=1, max_size=10)
    async with pool.acquire() as conn:
        async with conn.transaction():
            # A lock so two copies of the service starting at the same moment
            # do not both try to create the tables.
            await conn.execute("SELECT pg_advisory_xact_lock(7375)")
            await conn.execute(SCHEMA)
    return pool
