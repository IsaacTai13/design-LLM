"""Choose which earlier messages to send to the model (spec A3 and section 3).

The model has no memory. Each time, we send:
    [some earlier question/answer pairs ...] + [the current question]

The rules:
  1. The current question is ALWAYS sent. If it alone is too big,
     we refuse and ask the user to shorten it. We never cut it silently.
  2. Then we add earlier pairs from NEWEST to OLDEST while they still fit
     in the budget (1,536 tokens). The first pair that does not fit stops
     the search, so we never skip a pair and leave a gap in the story.
  3. We always add a question together with its answer, never half a pair.
  4. Optional: max_turns caps how many pairs we send (for the experiment
     "full history vs. last few turns").

Two strategies (setting MEMORY_STRATEGY):
  "recent"  rule 2 exactly: newest pairs first, stop at the first one that
            does not fit. Simple, but a long chat forgets its beginning.
  "hybrid"  (default) fill the budget in this order of priority:
              a. the newest keep_recent pairs, so the chat stays coherent
              b. older pairs RELEVANT to the question, best first (memory.py)
              c. whatever room is left: more recent pairs, newest first,
               stopping at the first one that does not fit
            Then everything is put back in time order before sending.
            Step b may leave gaps in the history; that is the point: an old
            relevant pair is worth more than a newer unrelated one.
            If the whole chat fits, hybrid sends exactly what recent sends.

Counting tokens:
  We do not have the model's tokenizer here, so we ESTIMATE. The estimate
  is deliberately on the high side, so we rarely send too much:
    - each Chinese/Japanese/Korean character  -> 1 token
    - each digit 0-9                          -> 1 token (Qwen splits numbers
                                                  into single digits)
    - every other 3 characters                -> 1 token
    - plus 5 tokens per message for the chat template's markers
  B does the exact check with the real tokenizer. If we were still too big,
  B answers "context_overflow" and we retry once with less history.
"""
import math
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from .memory import relevance_scores

PER_MESSAGE_OVERHEAD = 5


def _is_cjk(ch: str) -> bool:
    code = ord(ch)
    return (
        0x4E00 <= code <= 0x9FFF      # Chinese characters
        or 0x3400 <= code <= 0x4DBF   # rare Chinese characters
        or 0x3000 <= code <= 0x30FF   # CJK punctuation, Japanese kana
        or 0xAC00 <= code <= 0xD7AF   # Korean
        or 0xFF00 <= code <= 0xFFEF   # full-width letters and punctuation
    )


def estimate_tokens(text: str) -> int:
    one_each = 0  # characters that cost about one token each
    other = 0     # everything else (English letters, spaces, symbols)
    for ch in text:
        if ch.isdigit() or _is_cjk(ch):
            one_each += 1
        else:
            other += 1
    return one_each + math.ceil(other / 3)


def message_tokens(text: str) -> int:
    """Estimated cost of one message, including the template markers."""
    return estimate_tokens(text) + PER_MESSAGE_OVERHEAD


@dataclass
class ContextPlan:
    messages: List[Dict[str, str]]  # exactly what we will send to B
    turns_used: int                 # earlier pairs we included
    turns_available: int            # earlier complete pairs that exist
    estimated_tokens: int           # our estimate for all messages
    recalled_turns: int = 0         # pairs picked because they are relevant (hybrid only)


class QuestionTooLong(Exception):
    pass


def build_context(
    turns: List[Tuple[str, str]],
    question: str,
    budget: int,
    max_turns: Optional[int] = None,
    strategy: str = "recent",
    keep_recent: int = 2,
) -> ContextPlan:
    """turns = earlier (question, answer) pairs, OLDEST first."""
    question_cost = message_tokens(question)
    if question_cost > budget:
        raise QuestionTooLong()
    if strategy not in ("recent", "hybrid"):
        raise ValueError("unknown memory strategy: " + strategy)

    remaining = budget - question_cost
    limit = len(turns) if max_turns is None else max(0, max_turns)
    costs = [message_tokens(q) + message_tokens(a) for q, a in turns]
    picked = set()   # indexes into turns

    def newest_first():
        """Add pairs from the newest backwards; stop at the first that does not fit."""
        nonlocal remaining
        for i in range(len(turns) - 1, -1, -1):
            if len(picked) >= limit:
                return
            if i in picked:
                continue   # already chosen as relevant
            if costs[i] > remaining:
                return     # no gaps
            picked.add(i)
            remaining -= costs[i]

    if strategy == "recent":
        newest_first()   # rule 2: no gaps
    else:
        # a. the newest keep_recent pairs (no gaps among them)
        saved_limit, limit = limit, min(limit, keep_recent)
        newest_first()
        limit = saved_limit

        # b. older pairs that share words with the question, best first
        older = [i for i in range(len(turns)) if i not in picked]
        scores = relevance_scores(question, [turns[i][0] + " " + turns[i][1] for i in older])
        ranked = sorted(
            (pair for pair in zip(scores, older) if pair[0] > 0),
            key=lambda pair: (-pair[0], -pair[1]),   # higher score first; ties: newer first
        )
        for _, i in ranked:
            if len(picked) >= limit:
                break
            if costs[i] <= remaining:
                picked.add(i)
                remaining -= costs[i]

        # c. fill what is left with more recent pairs, newest first. Stop at the
        #    first one that does not fit, so we never jump back and grab some
        #    random old pair just because it happens to be short.
        newest_first()

    # "Recalled" = pairs the plain recent strategy would have left out.
    # These are the ones the relevance search brought back.
    recalled = 0
    if strategy == "hybrid":
        recent_only = build_context(turns, question, budget, max_turns, strategy="recent")
        recalled = len(picked) - len(picked & set(range(len(turns) - recent_only.turns_used, len(turns))))

    messages: List[Dict[str, str]] = []
    for i in sorted(picked):   # back to oldest-first, the order the model expects
        q, a = turns[i]
        messages.append({"role": "user", "content": q})
        messages.append({"role": "assistant", "content": a})
    messages.append({"role": "user", "content": question})

    return ContextPlan(
        messages=messages,
        turns_used=len(picked),
        turns_available=len(turns),
        estimated_tokens=budget - remaining,
        recalled_turns=recalled,
    )
