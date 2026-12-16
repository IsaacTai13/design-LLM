"""Memory retrieval: bringing back an old, relevant turn when the chat is too long.

Unit tests need no database. The last test goes through the whole service
with the fake gateway, to prove the setting is really used.
"""
import pytest

from app import config
from app.context import build_context, message_tokens
from app.memory import relevance_scores, tokenize
from tests.helpers import ask, new_conversation

FACT = ("My dog's name is Biscuit.", "Got it, I will remember that.")
QUESTION = "What is my dog's name?"


def small_talk(n):
    """n unrelated pairs, each about 60 tokens, so 30 of them overflow 1,536."""
    return [
        ("Tell me fact number {} about load balancers and caching layers.".format(i),
         "Fact {}: a load balancer spreads requests across servers, and a cache keeps "
         "hot data close so repeated reads are fast and cheap.".format(i))
        for i in range(n)
    ]


def sent_texts(plan):
    return [m["content"] for m in plan.messages]


# ---------- memory.py: tokens and scores ----------

def test_tokenize_drops_common_words_and_splits_chinese_into_pairs():
    assert tokenize("What is my dog's name?") == ["dog", "name"]
    # Three Chinese characters -> two overlapping pairs (escapes keep the file ASCII).
    assert tokenize("\u6211\u7684\u72d7") == ["\u6211\u7684", "\u7684\u72d7"]


def test_relevant_turn_scores_highest_and_unrelated_scores_zero():
    docs = [" ".join(FACT)] + [" ".join(p) for p in small_talk(3)]
    scores = relevance_scores(QUESTION, docs)
    assert scores[0] > 0
    assert scores[1:] == [0.0, 0.0, 0.0]


# ---------- context.py: the hybrid strategy ----------

def test_long_chat_recent_forgets_but_hybrid_recalls():
    turns = [FACT] + small_talk(30)
    recent = build_context(turns, QUESTION, budget=1536, strategy="recent")
    hybrid = build_context(turns, QUESTION, budget=1536, strategy="hybrid")

    assert FACT[0] not in sent_texts(recent)      # pushed out by newer small talk
    assert FACT[0] in sent_texts(hybrid)          # brought back
    assert hybrid.recalled_turns == 1
    assert hybrid.estimated_tokens <= 1536


def test_short_chat_hybrid_sends_exactly_what_recent_sends():
    turns = [FACT] + small_talk(3)
    recent = build_context(turns, QUESTION, budget=1536, strategy="recent")
    hybrid = build_context(turns, QUESTION, budget=1536, strategy="hybrid")
    assert hybrid.messages == recent.messages
    assert hybrid.recalled_turns == 0


def test_hybrid_keeps_newest_pairs_and_time_order():
    turns = [FACT] + small_talk(30)
    plan = build_context(turns, QUESTION, budget=1536, strategy="hybrid", keep_recent=2)
    texts = sent_texts(plan)
    # The newest two pairs are there, right before the question.
    assert texts[-5:-1] == [turns[-2][0], turns[-2][1], turns[-1][0], turns[-1][1]]
    # The recalled fact comes first, because it is the oldest.
    assert texts[0] == FACT[0]
    assert texts[-1] == QUESTION


def test_unrelated_question_recalls_nothing_and_fills_with_recent():
    turns = [FACT] + small_talk(30)
    plan = build_context(turns, "Summarize our talk.", budget=1536, strategy="hybrid")
    assert plan.recalled_turns == 0
    assert FACT[0] not in sent_texts(plan)
    assert plan.turns_used > 2   # the left-over budget still goes to recent turns


def test_hybrid_respects_max_turns_and_budget():
    turns = [FACT] + small_talk(30)
    plan = build_context(turns, QUESTION, budget=1536, strategy="hybrid", max_turns=3)
    assert plan.turns_used == 3
    assert FACT[0] in sent_texts(plan)       # relevance beats the 3rd newest pair
    small = build_context(turns, QUESTION, budget=200, strategy="hybrid")
    assert small.estimated_tokens <= 200
    assert sum(message_tokens(t) for t in sent_texts(small)) == small.estimated_tokens


def test_unknown_strategy_is_rejected():
    with pytest.raises(ValueError):
        build_context([], "q", budget=100, strategy="magic")


# ---------- through the whole service ----------

async def test_service_uses_hybrid_memory_in_a_long_chat(client, gateway_state, monkeypatch):
    monkeypatch.setattr(config, "MEMORY_STRATEGY", "hybrid")
    cid = await new_conversation(client, "alice")
    await ask(client, "alice", cid, FACT[0])
    for q, _ in small_talk(15):
        await ask(client, "alice", cid, q)   # the fake answers grow, so the chat overflows

    events = await ask(client, "alice", cid, QUESTION)
    sent = gateway_state["last_request"]["body"]["messages"]
    user_texts = [m["content"] for m in sent if m["role"] == "user"]

    assert user_texts[0] == FACT[0]          # the old fact was sent again, first (oldest)
    assert user_texts[-1] == QUESTION
    done = [e for e in events if e["type"] == "done"][0]
    # The fake gateway repeats earlier messages in its answers, so several old
    # answers also mention "dog" and "name". We only require at least one recall.
    assert done["recalled_turns"] >= 1
    assert done["history_turns"] < 16        # not everything fit: this was a real recall
