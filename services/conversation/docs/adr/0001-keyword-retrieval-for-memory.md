# ADR 0001: Keyword retrieval (BM25) for chat memory, not embeddings

- Status: Accepted (2026-12-16)
- Owner: Person A (conversation service)
- Code: `app/memory.py`, `app/context.py` (`hybrid` strategy), PR #3

## Context

The model has no memory, so every request carries some earlier turns. The shared
spec gives the conversation service **1,536 tokens** for messages (2,048 per slot
minus 256 for the system prompt and template, minus 256 for the answer).

The first version kept only the **newest** turns that fit. In a long chat the start
falls out of the budget, so a fact like "My dog's name is Biscuit" in turn 1 is
forgotten. Measured with the real model: in a 30-turn chat, recall of an early fact
was **0%**.

Constraints:

- One day before the demo; deployment (CDK) not done yet.
- Must not affect Person B's layer: the gateway's 4 model slots are shared with
  the TA's live load test.
- The container should stay small and start fast on Fargate.

## Options

| Option | How it finds old turns | Pros | Cons |
|---|---|---|---|
| A. Recent only (old behavior) | Does not | Simplest, no gaps | Long chats forget the beginning (0% recall) |
| B. Keyword retrieval (BM25) | Shared words between the question and each old turn | ~100 lines of Python, no new dependency, no new service, under 1 ms | Misses paraphrases that share no words |
| C. Embeddings (vector search) | Meaning similarity | Finds paraphrases | Needs an embedding model somewhere (see below) |
| D. LLM summary of old turns | Model rewrites history | Compact | Extra model calls on B's slots and quota; slower; can drop facts |

Where an embedding model (C) would have to run:

- on B's llama-server: changes B's service and uses the slots the load test needs;
- inside A's container: PyTorch-sized image, slower cold start, more memory, CDK changes;
- as a managed service (e.g. Bedrock): new IAM permissions, new cost, CDK changes.

## Decision

Use **B (BM25)** inside a `hybrid` strategy, now the default
(`MEMORY_STRATEGY=hybrid`):

1. keep the newest 2 pairs (coherence);
2. add older pairs relevant to the question, best score first;
3. fill the rest of the budget with recent pairs, stopping at the first that does not fit.

Everything is sent in time order. If the whole chat fits, the result is exactly
what option A sends.

## Consequences

Gains (real model, 10 keyword cases; laptop: 2 runs each; AWS deployment: 1 run):

- Long chats: keyword-question recall **0% -> 100%**, at about the same token cost
  (~1,450 vs ~1,480 estimated tokens), on the laptop **and on the AWS deployment**.
  It replaces an unrelated middle turn; it does not add tokens.
- Short chats: identical to the old behavior (no regression).
- No change for Person B: same request format, same budget.
- One setting to roll back: `MEMORY_STRATEGY=recent`.

Costs:

- **Paraphrased questions still fail** (0% in the eval): "Which snack should I avoid?"
  does not match "I am allergic to peanuts".
- History can have gaps (some middle turns are skipped).
- Every old turn of the conversation is scored on each question: O(turns), fine at
  this scale, not for very long histories.
- **Slower first token on CPU (found on AWS, 2026-12-16)**: a recalled turn goes at the
  start of the history, so llama-server's prompt cache cannot reuse the previous prompt
  and processes all ~1,500 tokens again. TTFT p50 was 19.8 s for `hybrid` vs 0.76 s for
  `recent` (4 vCPU Fargate). The eval exaggerates the gap: it repeats the same small talk,
  and in a real over-budget chat `recent` also changes the beginning every turn. A
  `hybrid` request that recalled nothing ran at 0.23 s, which confirms the cause.

## Revisit when

- After the demo: swap the scoring function for embeddings (only `app/memory.py`
  changes) and re-run `eval/run_eval.py --long 30` to compare.
- If conversations grow to thousands of turns: index the text in PostgreSQL
  (full-text search or pgvector) instead of scoring in Python.
- If first-token time matters more than recall: keep the beginning of the prompt stable
  (for example, place recalled turns after the recent window, right before the question)
  and measure TTFT on real multi-turn chats, not only the scripted eval.
