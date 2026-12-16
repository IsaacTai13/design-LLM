"""Memory, errors, retries (spec A2, A3, A4 and section 4)."""
from tests.helpers import as_user, ask, messages_of, new_conversation


def sent_texts(gateway_state) -> str:
    """All message text the fake gateway received in its last request."""
    return " ".join(m["content"] for m in gateway_state["last_request"]["body"]["messages"])


# ---------------------------------------------------------------------------
# Memory: the "Northeastern" test from Person-A-Conversation.md
# ---------------------------------------------------------------------------
async def test_follow_up_carries_history_in_same_conversation(client, gateway_state):
    conv = await new_conversation(client, "alice")
    await ask(client, "alice", conv, "I study at Northeastern.")
    events = await ask(client, "alice", conv, "Where do I study?")
    assert events[-1]["type"] == "done"
    # Check what was SENT, not what the model said (spec: do not trust a lucky guess).
    assert "Northeastern" in sent_texts(gateway_state)


async def test_other_conversation_and_other_user_get_no_history(client, gateway_state):
    conv1 = await new_conversation(client, "alice")
    await ask(client, "alice", conv1, "I study at Northeastern.")

    conv2 = await new_conversation(client, "alice")
    await ask(client, "alice", conv2, "Where do I study?")
    assert "Northeastern" not in sent_texts(gateway_state)

    conv3 = await new_conversation(client, "bob")
    await ask(client, "bob", conv3, "Where do I study?")
    assert "Northeastern" not in sent_texts(gateway_state)


async def test_messages_are_saved_in_order(client):
    conv = await new_conversation(client, "alice")
    await ask(client, "alice", conv, "first")
    await ask(client, "alice", conv, "second")
    msgs = await messages_of(client, "alice", conv)
    assert [m["role"] for m in msgs] == ["user", "assistant", "user", "assistant"]
    assert [m["status"] for m in msgs] == ["complete"] * 4
    assert msgs[0]["content"] == "first" and msgs[2]["content"] == "second"


# ---------------------------------------------------------------------------
# Errors from B (spec section 4)
# ---------------------------------------------------------------------------
async def test_error_then_done_counts_as_failure(client, gateway_state):
    conv = await new_conversation(client, "alice")
    events = await ask(client, "alice", conv, "please #error-then-done")
    assert events[-1]["type"] == "error"
    assert not any(e["type"] == "done" for e in events)

    msgs = await messages_of(client, "alice", conv)
    assert msgs[1]["status"] == "incomplete"   # some words arrived before the error

    # The broken answer must NOT be used as history next time.
    await ask(client, "alice", conv, "next question")
    assert "#error-then-done" not in sent_texts(gateway_state)


async def test_stream_cut_keeps_partial_answer_marked_incomplete(client):
    conv = await new_conversation(client, "alice")
    events = await ask(client, "alice", conv, "please #cut")
    assert events[-1] == {
        "type": "error",
        "error": "stream_interrupted",
        "message": events[-1]["message"],
        "partial": True,
    }
    msgs = await messages_of(client, "alice", conv)
    assert msgs[1]["status"] == "incomplete"
    assert msgs[1]["content"] != ""


async def test_each_error_code_is_passed_on(client):
    conv = await new_conversation(client, "alice")
    for word, code in [
        ("#ratelimit", "rate_limited"),
        ("#overload", "overloaded"),
        ("#timeout", "timeout"),
        ("#blocked", "blocked"),
    ]:
        events = await ask(client, "alice", conv, "test " + word)
        assert events[-1]["type"] == "error"
        assert events[-1]["error"] == code
        assert events[-1]["message"]  # a friendly sentence for the user


async def test_blocked_answer_text_is_not_saved(client):
    conv = await new_conversation(client, "alice")
    await ask(client, "alice", conv, "test #blocked")
    msgs = await messages_of(client, "alice", conv)
    assert msgs[1]["status"] == "blocked"
    assert msgs[1]["content"] == ""


async def test_question_too_long_is_refused_and_nothing_saved(client):
    conv = await new_conversation(client, "alice")
    res = await client.post(
        "/api/conversations/{}/messages".format(conv),
        json={"content": "word " * 3000},
        headers=as_user("alice"),
    )
    assert res.status_code == 400
    assert res.json()["error"] == "question_too_long"
    assert await messages_of(client, "alice", conv) == []


async def test_context_overflow_retries_once_with_less_history(client, gateway_state):
    conv = await new_conversation(client, "alice")
    for i in range(4):
        await ask(client, "alice", conv, "fact number {}".format(i))

    # The fake says "overflow" when it gets more than 5 messages.
    # First try: 4 pairs + question = 9 messages -> overflow.
    # Retry: 2 pairs + question = 5 messages -> OK.
    events = await ask(client, "alice", conv, "summary please #overflow")
    assert events[-1]["type"] == "done"
    assert any(e.get("stage") == "retrying_with_shorter_history" for e in events)
    assert len(gateway_state["last_request"]["body"]["messages"]) == 5


# ---------------------------------------------------------------------------
# Retries must not write duplicates (spec A4)
# ---------------------------------------------------------------------------
async def test_retry_with_same_id_reuses_rows(client, gateway_state):
    conv = await new_conversation(client, "alice")

    # First try fails (the fake is "flaky": busy the first time).
    events = await ask(client, "alice", conv, "hello #flaky", client_msg_id="msg-1")
    assert events[-1]["error"] == "overloaded"

    # Retry with the same id: now it works, and there are still only 2 rows.
    events = await ask(client, "alice", conv, "hello #flaky", client_msg_id="msg-1")
    assert events[-1]["type"] == "done"
    msgs = await messages_of(client, "alice", conv)
    assert len(msgs) == 2 and msgs[1]["status"] == "complete"

    # Retry once more: the saved answer is replayed, the model is NOT called again.
    calls_before = gateway_state["requests"]
    events = await ask(client, "alice", conv, "hello #flaky", client_msg_id="msg-1")
    assert events[-1]["type"] == "done" and events[-1]["replayed"] is True
    assert gateway_state["requests"] == calls_before
    assert len(await messages_of(client, "alice", conv)) == 2


async def test_first_question_becomes_title(client):
    conv = await new_conversation(client, "alice")
    await ask(client, "alice", conv, "How do load balancers work?")
    convs = (await client.get("/api/conversations", headers=as_user("alice"))).json()
    assert convs[0]["title"] == "How do load balancers work?"
