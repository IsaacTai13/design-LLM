"""Find the earlier turns that are RELEVANT to the new question.

Why this exists:
  The token budget (1,536) only fits the last ~20 short turns. If the user
  said something important at the start of a long conversation ("my dog's
  name is Biscuit"), keeping only the newest turns forgets it. Here we
  score every older turn against the new question, so context.py can bring
  back the old turn that matters instead of a newer one that does not.

How we score: BM25, the classic search-engine formula.
  For every word that appears in BOTH the question and an old turn:
    - rare words count more  ("biscuit", "locker"  >  "what", "is")
    - a word repeated in a turn counts a bit more, but with diminishing returns
    - long turns are slightly penalised, so they do not win just by being long
  A turn that shares no words with the question scores 0 and is never picked.

What it cannot do (honest limits, see the README):
  It matches WORDS, not meaning. "What snack should I avoid?" does not match
  "I am allergic to peanuts". Fixing that needs embeddings (a vector model);
  we chose not to add one: no new service, no new cost, nothing changes for
  Person B, and this runs in well under a millisecond per conversation.

Chinese text has no spaces, so for Chinese we use pairs of neighbouring
characters ("bigrams") as the "words": a 3-character phrase ABC becomes AB, BC.
"""
import math
import re
from typing import Dict, List, Sequence

# Very common English words. They match almost everything, so they only add noise.
STOPWORDS = frozenset("""
a an the and or but if of to in on at by for from with about as into than then
is am are was were be been being do does did have has had will would can could
should shall may might must i me my mine we us our you your he him his she her
it its they them their this that these those there here what which who whom
whose when where why how not no yes so very just also too please tell say said
""".split())

# Runs of Latin letters/digits, or runs of Chinese characters.
_WORD = re.compile(r"[a-z0-9]+|[\u4e00-\u9fff\u3400-\u4dbf]+")

# BM25's two standard knobs (the usual textbook values).
K1 = 1.2   # how fast repeated words stop adding score
B = 0.75   # how much long turns are penalised


def tokenize(text: str) -> List[str]:
    """Turn text into the list of "words" we compare."""
    words: List[str] = []
    for run in _WORD.findall(text.lower()):
        if run[0].isascii():
            if len(run) > 1 and run not in STOPWORDS:
                words.append(run)
        elif len(run) == 1:
            words.append(run)  # a single Chinese character
        else:
            words.extend(run[i:i + 2] for i in range(len(run) - 1))  # bigrams
    return words


def relevance_scores(question: str, documents: Sequence[str]) -> List[float]:
    """One BM25 score per document (higher = more relevant to the question).

    documents = the text of each earlier turn (question + answer together).
    """
    query = set(tokenize(question))
    docs = [tokenize(d) for d in documents]
    if not query or not docs:
        return [0.0] * len(documents)

    n = len(docs)
    avg_len = sum(len(d) for d in docs) / n or 1.0

    # In how many turns does each query word appear? (df = document frequency)
    df: Dict[str, int] = {w: 0 for w in query}
    for d in docs:
        for w in query.intersection(d):
            df[w] += 1

    scores = []
    for d in docs:
        counts: Dict[str, int] = {}
        for w in d:
            if w in query:
                counts[w] = counts.get(w, 0) + 1
        score = 0.0
        for w, tf in counts.items():
            # Rare word -> big idf. The "+1" keeps it positive even for common words.
            idf = math.log(1 + (n - df[w] + 0.5) / (df[w] + 0.5))
            score += idf * tf * (K1 + 1) / (tf + K1 * (1 - B + B * len(d) / avg_len))
        scores.append(score)
    return scores
