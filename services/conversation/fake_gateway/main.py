"""A fake version of Person B's gateway, so Person A can work alone.

It speaks the same API as the shared spec (POST /v1/chat with X-API-Key),
but there is no model. Its answer lists the user messages it received,
so you can SEE which history the conversation service sent.

Put a magic word in your message to make it misbehave on purpose:
  #blocked          -> 400 {"error": "blocked"}
  #ratelimit        -> 429 {"error": "rate_limited"}
  #overload         -> 503 {"error": "overloaded"}
  #timeout          -> 504 {"error": "timeout"}
  #overflow         -> 400 {"error": "context_overflow"} if MORE than 5 messages were sent
  #flaky            -> 503 the first time this exact text arrives, normal the second time
  #error-then-done  -> a few words, then an error event, then a done event
                       (the real W12 gateway can do this)
  #cut              -> a few words, then the connection just drops (no done)
  #slow             -> a long, slow answer (to try the Stop button)

Debug routes:
  GET  /_last_request   exactly what the last /v1/chat call received (key removed)
  GET  /_stats          how many requests arrived, how many the client cancelled
  POST /_reset          clear the stats

Run it:  uvicorn fake_gateway.main:app --port 9000
"""
import asyncio
import json
import os

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

from app.auth import hash_key, load_key_table

app = FastAPI(title="Fake Gateway (Person B stand-in)")

# Same key file as the conversation service (spec: one shared mapping).
KEYS = load_key_table()

STATE = {}


def reset_state():
    STATE.clear()
    STATE.update({
        "requests": 0,
        "cancelled": 0,
        "last_request": None,
        "flaky_seen": set(),
        # Seconds between words. Tests set this to 0; the eval can use
        # FAKE_DELAY_S=0 so long runs finish in seconds.
        "delay": float(os.getenv("FAKE_DELAY_S", "0.05")),
    })


reset_state()


def sse(obj: dict) -> str:
    return "data: {}\n\n".format(json.dumps(obj))


def make_answer(messages) -> str:
    """An answer that shows what history arrived."""
    earlier = [m["content"] for m in messages[:-1] if m["role"] == "user"]
    question = messages[-1]["content"] if messages else ""
    if earlier:
        memory = "Earlier you told me: " + " | ".join(earlier) + "."
    else:
        memory = "I have no earlier messages."
    return "(fake model) I received {} messages. {} Your question was: {}".format(
        len(messages), memory, question
    )


async def stream_words(words, mode: str):
    """Send the answer one word at a time, in the W12 event format."""
    finished = False
    try:
        for i, word in enumerate(words):
            if mode == "cut" and i == 3:
                # Simulate a crash: the server dies mid-answer, no "done".
                raise RuntimeError("fake connection drop")
            if mode == "error-then-done" and i == 3:
                yield sse({"type": "error", "error": "upstream", "status": 503, "detail": "fake failure"})
                yield sse({"type": "done", "output_tokens": 3})
                finished = True
                return
            yield sse({"type": "delta", "text": word if i == 0 else " " + word})
            await asyncio.sleep(STATE["delay"])
        yield sse({"type": "done", "output_tokens": len(words), "ttft_ms": 1.0, "blocked": False})
        finished = True
    finally:
        # If we did not reach the end and it was not our own "cut",
        # the client closed the connection: that is a cancel.
        if not finished and mode != "cut":
            STATE["cancelled"] += 1


@app.post("/v1/chat")
async def chat(request: Request):
    key = request.headers.get("x-api-key", "")
    user_id = KEYS.get(hash_key(key)) if key else None
    if user_id is None:
        return JSONResponse({"error": "invalid_api_key"}, status_code=401)

    body = await request.json()
    STATE["requests"] += 1
    STATE["last_request"] = {"user_id": user_id, "body": body}

    messages = body.get("messages", [])
    last = messages[-1]["content"] if messages else ""

    # --- Errors before the stream starts ------------------------------------
    if "#blocked" in last:
        return JSONResponse({"error": "blocked"}, status_code=400)
    if "#ratelimit" in last:
        return JSONResponse({"error": "rate_limited"}, status_code=429)
    if "#overload" in last:
        return JSONResponse({"error": "overloaded"}, status_code=503)
    if "#timeout" in last:
        return JSONResponse({"error": "timeout"}, status_code=504)
    if "#overflow" in last and len(messages) > 5:
        return JSONResponse({"error": "context_overflow"}, status_code=400)
    if "#flaky" in last and last not in STATE["flaky_seen"]:
        STATE["flaky_seen"].add(last)
        return JSONResponse({"error": "overloaded"}, status_code=503)

    # --- A normal (or misbehaving) answer -----------------------------------
    mode = "normal"
    if "#error-then-done" in last:
        mode = "error-then-done"
    elif "#cut" in last:
        mode = "cut"

    answer = make_answer(messages)
    if "#slow" in last:
        answer = " ".join(["word{}".format(i) for i in range(1, 121)])
    words = answer.split(" ")

    if not body.get("stream"):
        return {"text": answer, "blocked": False, "output_tokens": len(words)}
    return StreamingResponse(stream_words(words, mode), media_type="text/event-stream")


@app.get("/_last_request")
async def last_request():
    return STATE["last_request"]


@app.get("/_stats")
async def stats():
    return {"requests": STATE["requests"], "cancelled": STATE["cancelled"]}


@app.post("/_reset")
async def reset():
    reset_state()
    return {"ok": True}
