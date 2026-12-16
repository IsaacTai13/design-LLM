"""Unit tests for choosing history (spec A3). No database or network needed."""
import pytest

from app.context import QuestionTooLong, build_context, estimate_tokens, message_tokens


def test_estimate_counts_chinese_and_digits_one_each():
    # "\u4f60\u597d" is "ni hao" (hello) written in 2 Chinese characters.
    # Written as escapes so every file stays plain ASCII (course format rule).
    assert estimate_tokens("\u4f60\u597d") == 2
    assert estimate_tokens("12345") == 5          # 5 digits
    assert estimate_tokens("abcdef") == 2         # 6 letters / 3


def test_current_question_is_always_last_and_kept():
    turns = [("q1", "a1"), ("q2", "a2")]
    plan = build_context(turns, "now?", budget=1000)
    assert plan.messages[-1] == {"role": "user", "content": "now?"}
    assert plan.turns_used == 2


def test_question_too_long_is_refused_not_cut():
    with pytest.raises(QuestionTooLong):
        build_context([], "x" * 5000, budget=100)


def test_keeps_newest_pairs_when_budget_is_small():
    turns = [("old question " * 5, "old answer " * 5), ("new q", "new a")]
    question = "now?"
    # Budget: room for the question and the small newest pair only.
    budget = message_tokens(question) + message_tokens("new q") + message_tokens("new a")
    plan = build_context(turns, question, budget=budget)
    contents = [m["content"] for m in plan.messages]
    assert contents == ["new q", "new a", "now?"]
    assert plan.turns_used == 1 and plan.turns_available == 2


def test_no_gap_in_history():
    # The middle pair is huge. We must stop there, not skip it and take the oldest.
    turns = [("tiny1", "tiny1"), ("huge " * 500, "huge"), ("tiny3", "tiny3")]
    plan = build_context(turns, "q", budget=100)
    contents = [m["content"] for m in plan.messages]
    assert "tiny1" not in contents
    assert contents == ["tiny3", "tiny3", "q"]


def test_max_turns_caps_history():
    turns = [("q{}".format(i), "a{}".format(i)) for i in range(10)]
    plan = build_context(turns, "now?", budget=10000, max_turns=2)
    assert plan.turns_used == 2
    assert [m["content"] for m in plan.messages] == ["q8", "a8", "q9", "a9", "now?"]


def test_max_turns_zero_sends_only_the_question():
    plan = build_context([("q", "a")], "now?", budget=10000, max_turns=0)
    assert plan.messages == [{"role": "user", "content": "now?"}]
