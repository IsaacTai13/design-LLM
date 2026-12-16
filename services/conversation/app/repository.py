"""All database reads and writes for conversations and messages.

THE ISOLATION RULE (spec A1):
  Every function that takes user_id puts "AND user_id = $..." in its SQL.
  If a conversation belongs to someone else, it looks exactly like
  "not found". So user B can never read, write, or delete user A's
  conversation, even if B knows its id.
"""
import uuid
from dataclasses import dataclass
from typing import List, Optional, Tuple

import asyncpg

DEFAULT_TITLE = "New chat"


def _conversation_dict(row) -> dict:
    """Turn a database row into plain JSON-friendly data."""
    return {
        "id": str(row["id"]),
        "title": row["title"],
        "created_at": row["created_at"].isoformat(),
        "updated_at": row["updated_at"].isoformat(),
    }


# ---------------------------------------------------------------------------
# Conversations
# ---------------------------------------------------------------------------
async def list_conversations(pool: asyncpg.Pool, user_id: str) -> List[dict]:
    rows = await pool.fetch(
        """SELECT id, title, created_at, updated_at
             FROM conversations
            WHERE user_id = $1
            ORDER BY updated_at DESC""",
        user_id,
    )
    return [_conversation_dict(r) for r in rows]


async def create_conversation(pool: asyncpg.Pool, user_id: str, title: Optional[str]) -> dict:
    row = await pool.fetchrow(
        """INSERT INTO conversations (id, user_id, title)
           VALUES ($1, $2, $3)
           RETURNING id, title, created_at, updated_at""",
        uuid.uuid4(),  # random id: cannot be guessed, unlike 1, 2, 3...
        user_id,
        (title or DEFAULT_TITLE)[:100],
    )
    return _conversation_dict(row)


async def delete_conversation(pool: asyncpg.Pool, user_id: str, conversation_id: uuid.UUID) -> bool:
    """True if we deleted it. False if it does not exist OR is not yours."""
    result = await pool.execute(
        "DELETE FROM conversations WHERE id = $1 AND user_id = $2",
        conversation_id,
        user_id,
    )
    return result == "DELETE 1"


# ---------------------------------------------------------------------------
# Messages
# ---------------------------------------------------------------------------
async def list_messages(pool: asyncpg.Pool, user_id: str, conversation_id: uuid.UUID) -> Optional[List[dict]]:
    """All messages of one conversation, in order. None if not yours."""
    owned = await pool.fetchval(
        "SELECT 1 FROM conversations WHERE id = $1 AND user_id = $2",
        conversation_id,
        user_id,
    )
    if owned is None:
        return None
    rows = await pool.fetch(
        """SELECT id, seq, role, content, status, error, client_msg_id, created_at
             FROM messages
            WHERE conversation_id = $1
            ORDER BY seq""",
        conversation_id,
    )
    return [
        {
            "id": str(r["id"]),
            "seq": r["seq"],
            "role": r["role"],
            "content": r["content"],
            "status": r["status"],
            "error": r["error"],
            "client_msg_id": r["client_msg_id"],
            "created_at": r["created_at"].isoformat(),
        }
        for r in rows
    ]


async def completed_turns(pool: asyncpg.Pool, conversation_id: uuid.UUID, before_seq: int) -> List[Tuple[str, str]]:
    """Earlier (question, answer) pairs whose answer is COMPLETE, oldest first.

    Spec: unfinished, failed or blocked answers must not go into the next
    round's history. So we join each question (seq n) with its answer
    (seq n + 1) and keep only pairs where the answer status is 'complete'.
    """
    rows = await pool.fetch(
        """SELECT q.content AS question, a.content AS answer
             FROM messages q
             JOIN messages a
               ON a.conversation_id = q.conversation_id
              AND a.seq = q.seq + 1
            WHERE q.conversation_id = $1
              AND q.role = 'user'
              AND a.role = 'assistant'
              AND a.status = 'complete'
              AND q.seq < $2
            ORDER BY q.seq""",
        conversation_id,
        before_seq,
    )
    return [(r["question"], r["answer"]) for r in rows]


@dataclass
class Turn:
    """One question/answer pair that is about to be answered."""

    conversation_id: uuid.UUID
    user_message_id: uuid.UUID
    assistant_message_id: uuid.UUID
    user_seq: int
    question: str
    # Set only when this exact question (same client_msg_id) was ALREADY
    # answered. Then we just send the saved answer again, no model call.
    replay_answer: Optional[str] = None


class TurnInProgress(Exception):
    """The same question is still being answered right now."""


async def start_turn(
    pool: asyncpg.Pool,
    user_id: str,
    conversation_id: uuid.UUID,
    question: str,
    client_msg_id: Optional[str],
) -> Optional[Turn]:
    """Save a new question plus an empty "pending" answer. None if not yours.

    Retries (spec A4: "retry must not write the same message twice"):
      If the browser sends a client_msg_id we have seen before in this
      conversation, we reuse those two rows instead of adding new ones:
        - answer already complete -> return it for replay
        - answer still pending    -> TurnInProgress
        - answer failed/stopped   -> reset it to pending and try again
    """
    async with pool.acquire() as conn:
        # A transaction: either everything below is saved, or nothing is.
        async with conn.transaction():
            # FOR UPDATE locks this conversation row until we finish, so two
            # questions sent at the same moment cannot get the same seq number.
            conv = await conn.fetchrow(
                "SELECT id, title FROM conversations WHERE id = $1 AND user_id = $2 FOR UPDATE",
                conversation_id,
                user_id,
            )
            if conv is None:
                return None

            if client_msg_id:
                old = await conn.fetchrow(
                    """SELECT q.id AS question_id, q.seq, q.content,
                              a.id AS answer_id, a.status, a.content AS answer
                         FROM messages q
                         JOIN messages a
                           ON a.conversation_id = q.conversation_id
                          AND a.seq = q.seq + 1
                        WHERE q.conversation_id = $1 AND q.client_msg_id = $2""",
                    conversation_id,
                    client_msg_id,
                )
                if old is not None:
                    turn = Turn(conversation_id, old["question_id"], old["answer_id"], old["seq"], old["content"])
                    if old["status"] == "complete":
                        turn.replay_answer = old["answer"]
                        return turn
                    if old["status"] == "pending":
                        raise TurnInProgress()
                    await conn.execute(
                        "UPDATE messages SET status = 'pending', content = '', error = NULL WHERE id = $1",
                        old["answer_id"],
                    )
                    return turn

            # A brand new question: it goes after the last message.
            next_seq = await conn.fetchval(
                "SELECT COALESCE(MAX(seq), 0) + 1 FROM messages WHERE conversation_id = $1",
                conversation_id,
            )
            question_id, answer_id = uuid.uuid4(), uuid.uuid4()
            await conn.execute(
                """INSERT INTO messages (id, conversation_id, seq, role, content, status, client_msg_id)
                   VALUES ($1, $2, $3, 'user', $4, 'complete', $5)""",
                question_id, conversation_id, next_seq, question, client_msg_id,
            )
            await conn.execute(
                """INSERT INTO messages (id, conversation_id, seq, role, content, status)
                   VALUES ($1, $2, $3, 'assistant', '', 'pending')""",
                answer_id, conversation_id, next_seq + 1,
            )
            # The first question becomes the conversation title.
            title = conv["title"]
            if title == DEFAULT_TITLE:
                title = question[:40]
            await conn.execute(
                "UPDATE conversations SET updated_at = now(), title = $2 WHERE id = $1",
                conversation_id,
                title,
            )
            return Turn(conversation_id, question_id, answer_id, next_seq, question)


async def finish_answer(pool: asyncpg.Pool, answer_id: uuid.UUID, content: str, status: str, error: Optional[str]):
    """Save the final answer text and how it ended."""
    await pool.execute(
        "UPDATE messages SET content = $2, status = $3, error = $4 WHERE id = $1",
        answer_id,
        content,
        status,
        error,
    )


async def recover_pending(pool: asyncpg.Pool) -> int:
    """On startup: answers still 'pending' were cut off by a restart.

    Mark them incomplete, otherwise their retry would say "still in
    progress" forever. (Safe because we run one copy of this service.)
    """
    result = await pool.execute(
        "UPDATE messages SET status = 'incomplete', error = 'server_restart' WHERE status = 'pending'"
    )
    return int(result.split()[-1])
