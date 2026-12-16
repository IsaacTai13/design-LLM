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


class QuestionTooLong(Exception):
    pass


def build_context(
    turns: List[Tuple[str, str]],
    question: str,
    budget: int,
    max_turns: Optional[int] = None,
) -> ContextPlan:
    """turns = earlier (question, answer) pairs, OLDEST first."""
    question_cost = message_tokens(question)
    if question_cost > budget:
        raise QuestionTooLong()

    remaining = budget - question_cost
    chosen: List[Tuple[str, str]] = []

    # Walk from the newest pair back to the oldest.
    for q, a in reversed(turns):
        if max_turns is not None and len(chosen) >= max_turns:
            break
        cost = message_tokens(q) + message_tokens(a)
        if cost > remaining:
            break  # stop here: no gaps in the history
        chosen.append((q, a))
        remaining -= cost

    chosen.reverse()  # back to oldest-first, the order the model expects

    messages: List[Dict[str, str]] = []
    for q, a in chosen:
        messages.append({"role": "user", "content": q})
        messages.append({"role": "assistant", "content": a})
    messages.append({"role": "user", "content": question})

    return ContextPlan(
        messages=messages,
        turns_used=len(chosen),
        turns_available=len(turns),
        estimated_tokens=budget - remaining,
    )
