"""Person A: the Conversation Service.

The big picture:

  browser --(X-API-Key)--> [THIS SERVICE] --(same X-API-Key)--> Person B's gateway --> model
                                |
                                +--> PostgreSQL (conversations + messages)

B's gateway has no memory. So every time the user asks something, we:
  1. check the API key            -> which user is this?           (auth.py)
  2. check the conversation is theirs                               (repository.py)
  3. save the question + an empty "pending" answer                  (repository.py)
  4. load earlier finished Q&A pairs, choose what fits (recent + relevant) (context.py)
  5. send them to B, pass the answer to the browser word by word    (gateway_client.py)
  6. save the final answer with how it ended                        (repository.py)

Routes for the browser:
  GET    /                                   the chat page
  GET    /health                             "am I alive?" for the load balancer
  GET    /api/me                             check a key, return the user_id
  GET    /api/conversations                  my conversations
  POST   /api/conversations                  new conversation
  DELETE /api/conversations/{id}             delete one of mine
  GET    /api/conversations/{id}/messages    all messages of one of mine
  POST   /api/conversations/{id}/messages    ask a question; the answer streams back
"""
import json
import time
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

import anyio
from fastapi import Depends, FastAPI, Request, Response
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

from . import auth, config, context, db, repository
from .auth import CurrentUser, current_user
from .errors import ApiError, user_message
from .gateway_client import GatewayClient
from .logs import log

STATIC_DIR = Path(__file__).parent / "static"


# ---------------------------------------------------------------------------
# Startup and shutdown
# ---------------------------------------------------------------------------
@asynccontextmanager
async def lifespan(app: FastAPI):
    # Things created once and shared by all requests live on app.state.
    app.state.key_table = auth.load_key_table()
    app.state.pool = await db.create_pool(config.DATABASE_URL)
    recovered = await repository.recover_pending(app.state.pool)
    app.state.gateway = GatewayClient(config.GATEWAY_URL)
    log(
        event="startup",
        gateway_url=config.GATEWAY_URL,
        users=len(app.state.key_table),
        token_budget=config.MESSAGES_TOKEN_BUDGET,
        history_max_turns=config.HISTORY_MAX_TURNS,
        memory_strategy=config.MEMORY_STRATEGY,
        recovered_pending_answers=recovered,
    )
    yield
    await app.state.gateway.close()
    await app.state.pool.close()


app = FastAPI(title="Design Claude - Conversation Service", lifespan=lifespan)


@app.exception_handler(ApiError)
async def handle_api_error(request: Request, exc: ApiError):
    """Every ApiError becomes {"error": code, "message": text}."""
    return JSONResponse({"error": exc.code, "message": exc.message}, status_code=exc.status)


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------
def sse(obj: dict) -> str:
    """Format one Server-Sent Event: a 'data:' line plus a blank line."""
    return "data: {}\n\n".format(json.dumps(obj))


def ms_since(start: float) -> float:
    return round((time.monotonic() - start) * 1000, 1)


SSE_HEADERS = {
    "Cache-Control": "no-cache",
    "X-Accel-Buffering": "no",  # tells proxies not to hold back the stream
}


# ---------------------------------------------------------------------------
# Basic routes
# ---------------------------------------------------------------------------
@app.get("/")
async def chat_page():
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/health")
async def health():
    return {"status": "ok"}


@app.get("/api/me")
async def me(user: CurrentUser = Depends(current_user)):
    """The page calls this when you type a key, to check it right away."""
    return {"user_id": user.user_id}


# ---------------------------------------------------------------------------
# Conversations (spec A1)
# ---------------------------------------------------------------------------
class NewConversation(BaseModel):
    title: Optional[str] = Field(default=None, max_length=100)


@app.get("/api/conversations")
async def list_conversations(request: Request, user: CurrentUser = Depends(current_user)):
    return await repository.list_conversations(request.app.state.pool, user.user_id)


@app.post("/api/conversations", status_code=201)
async def create_conversation(
    request: Request, body: Optional[NewConversation] = None, user: CurrentUser = Depends(current_user)
):
    title = body.title if body else None
    return await repository.create_conversation(request.app.state.pool, user.user_id, title)


@app.delete("/api/conversations/{conversation_id}", status_code=204)
async def delete_conversation(
    conversation_id: uuid.UUID, request: Request, user: CurrentUser = Depends(current_user)
):
    deleted = await repository.delete_conversation(request.app.state.pool, user.user_id, conversation_id)
    if not deleted:
        # Same answer for "does not exist" and "belongs to someone else",
        # so nobody can find out which conversation ids exist.
        raise ApiError(404, "not_found")
    return Response(status_code=204)


@app.get("/api/conversations/{conversation_id}/messages")
async def list_messages(
    conversation_id: uuid.UUID, request: Request, user: CurrentUser = Depends(current_user)
):
    messages = await repository.list_messages(request.app.state.pool, user.user_id, conversation_id)
    if messages is None:
        raise ApiError(404, "not_found")
    for m in messages:
        m["error_message"] = user_message(m["error"])
    return messages


# ---------------------------------------------------------------------------
# Asking a question (spec A3 + A4)
# ---------------------------------------------------------------------------
class SendMessage(BaseModel):
    content: str = Field(min_length=1, max_length=20000)
    # Made up by the browser for each new question. Sending the same id
    # again means "retry this question", not "ask a new one".
    client_msg_id: Optional[str] = Field(default=None, max_length=100)


@app.post("/api/conversations/{conversation_id}/messages")
async def send_message(
    conversation_id: uuid.UUID,
    body: SendMessage,
    request: Request,
    user: CurrentUser = Depends(current_user),
):
    started = time.monotonic()
    question = body.content.strip()
    if not question:
        raise ApiError(400, "empty_message")

    # Spec section 3: never cut the current question. Too long -> tell the user.
    if context.message_tokens(question) > config.MESSAGES_TOKEN_BUDGET:
        raise ApiError(400, "question_too_long")

    pool = request.app.state.pool
    try:
        turn = await repository.start_turn(pool, user.user_id, conversation_id, question, body.client_msg_id)
    except repository.TurnInProgress:
        raise ApiError(409, "already_in_progress")
    if turn is None:
        raise ApiError(404, "not_found")

    # Retry of a question that was already answered: send the saved answer.
    if turn.replay_answer is not None:
        return StreamingResponse(replay_answer(turn), media_type="text/event-stream", headers=SSE_HEADERS)

    gateway = request.app.state.gateway
    return StreamingResponse(
        relay_answer(pool, gateway, user, turn, started),
        media_type="text/event-stream",
        headers=SSE_HEADERS,
    )


async def replay_answer(turn: repository.Turn):
    yield sse({"type": "delta", "text": turn.replay_answer})
    yield sse({"type": "done", "message_id": str(turn.assistant_message_id), "replayed": True})


def choose_history(turns, question, max_turns):
    """Pick the earlier pairs to send, with the configured memory strategy."""
    return context.build_context(
        turns, question, config.MESSAGES_TOKEN_BUDGET, max_turns,
        strategy=config.MEMORY_STRATEGY, keep_recent=config.MEMORY_KEEP_RECENT,
    )


async def relay_answer(pool, gateway: GatewayClient, user: CurrentUser, turn: repository.Turn, started: float):
    """Stream the answer to the browser and save how it ended.

    Events we send to the browser:
      {"type": "status", "stage": "..."}   progress, before the first word
      {"type": "delta", "text": "..."}     a piece of the answer
      {"type": "done", ...stats}           finished normally
      {"type": "error", "error": code, "message": text, "partial": bool}

    If the user presses Stop, the browser closes the connection. Python
    then stops this function in the middle. The "finally" block below
    still runs, saves the partial answer as "incomplete", and closing the
    gateway stream tells B to stop generating.
    """
    answer_parts = []
    # Until we reach the end, assume the user went away (pressed Stop).
    outcome, error_code = "incomplete", "cancelled"
    first_token_ms = None
    gateway_stats = {}
    plan = None
    retried = False

    try:
        # --- Step 4: choose the history to send --------------------------
        yield sse({"type": "status", "stage": "loading_history"})
        turns = await repository.completed_turns(pool, turn.conversation_id, turn.user_seq)
        plan = choose_history(turns, turn.question, config.HISTORY_MAX_TURNS)
        yield sse({
            "type": "status",
            "stage": "waiting_for_model",
            "history_turns": plan.turns_used,
            "history_turns_available": plan.turns_available,
            "recalled_turns": plan.recalled_turns,
        })

        # --- Step 5: ask B, relay the answer ------------------------------
        # This loop runs once, or twice if B says "context_overflow" and we
        # can retry with less history (spec section 4: retry only once).
        while True:
            overflow = False
            events = gateway.stream_chat(plan.messages, user.api_key, config.MAX_OUTPUT_TOKENS)
            try:
                async for ev in events:
                    if ev.kind == "delta":
                        if first_token_ms is None:
                            first_token_ms = ms_since(started)
                        answer_parts.append(ev.text)
                        yield sse({"type": "delta", "text": ev.text})
                    elif ev.kind == "status":
                        # Optional progress from B. Not counted as the first word.
                        yield sse({"type": "status", "stage": "model_progress", "detail": ev.data})
                    elif ev.kind == "done":
                        outcome, error_code = "complete", None
                        gateway_stats = ev.data
                    elif ev.kind == "error":
                        can_shrink = (
                            ev.error == "context_overflow"
                            and not retried
                            and not answer_parts
                            and plan.turns_used > 0
                        )
                        if can_shrink:
                            overflow = True
                        else:
                            error_code = ev.error
                            if ev.error == "blocked":
                                outcome = "blocked"
                            elif answer_parts:
                                outcome = "incomplete"  # some words arrived, then it broke
                            else:
                                outcome = "failed"      # nothing arrived
            finally:
                # Always close the stream to B, even if we are being cancelled.
                # shield=True means "finish this cleanup even during a cancel".
                with anyio.CancelScope(shield=True):
                    await events.aclose()

            if not overflow:
                break
            # Retry once with half as many earlier pairs.
            retried = True
            plan = choose_history(turns, turn.question, max_turns=plan.turns_used // 2)
            yield sse({
                "type": "status",
                "stage": "retrying_with_shorter_history",
                "history_turns": plan.turns_used,
            })

    except Exception as exc:  # a bug or a database problem: report it, do not crash
        outcome = "incomplete" if answer_parts else "failed"
        error_code = "internal_error"
        log(event="turn_exception", error=type(exc).__name__, detail=str(exc)[:200])

    finally:
        # --- Step 6: save how it ended ------------------------------------
        # A blocked answer is not kept: it may contain the text the filter
        # was trying to stop.
        saved_text = "" if outcome == "blocked" else "".join(answer_parts)
        with anyio.CancelScope(shield=True):
            await repository.finish_answer(pool, turn.assistant_message_id, saved_text, outcome, error_code)
        log(
            event="turn_finished",
            user_id=user.user_id,
            conversation_id=str(turn.conversation_id),
            outcome=outcome,
            error=error_code,
            history_turns_sent=plan.turns_used if plan else None,
            history_turns_available=plan.turns_available if plan else None,
            recalled_turns=plan.recalled_turns if plan else None,
            est_input_tokens=plan.estimated_tokens if plan else None,
            overflow_retry=retried,
            ttft_ms=first_token_ms,
            total_ms=ms_since(started),
        )

    # We only get here if the browser is still connected.
    if outcome == "complete":
        yield sse({
            "type": "done",
            "message_id": str(turn.assistant_message_id),
            "ttft_ms": first_token_ms,
            "total_ms": ms_since(started),
            "history_turns": plan.turns_used,
            "recalled_turns": plan.recalled_turns,
            "est_input_tokens": plan.estimated_tokens,
            "gateway": gateway_stats,
        })
    else:
        yield sse({
            "type": "error",
            "error": error_code,
            "message": user_message(error_code),
            "partial": bool(answer_parts) and outcome != "blocked",
        })
