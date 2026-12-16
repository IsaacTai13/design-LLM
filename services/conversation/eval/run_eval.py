"""Memory experiment: full history vs. only the last few turns.

The question we want to answer (the "shared demo" in the team brief):
  If we send LESS history, how much faster is the answer,
  and how often does the model FORGET something the user said early on?

How one test works (cases are in eval/cases.json):
  turn 1      the user states a fact          "My dog's name is Biscuit."
  turns 2..N  unrelated small talk            (fixed text, same every run)
  final       a question that needs the fact  "What is my dog's name?"

The earlier answers are written in the file, not generated, so every
strategy sees exactly the same history. Only the final question goes to
the model. We then check whether the answer contains the expected word.

Strategies:
  recent  newest pairs that fit in the 1,536-token budget ("full" is an alias)
  hybrid  newest 2 pairs + older pairs relevant to the question (the default
          in the service, see app/context.py and app/memory.py)
  lastK   at most the last K question/answer pairs (e.g. last4, last1)

Long conversations (--long N): every case gets N small-talk turns instead of
its own number, so the fact at turn 1 no longer fits in the budget. This is
where "recent" forgets and "hybrid" should remember.

Paraphrase cases ("paraphrase": true in cases.json) ask about the fact with
almost no shared words. Keyword retrieval is expected to miss them; they are
reported on their own line so the limitation is measured, not hidden.

Usage (from services/conversation, with the gateway running):
  EVAL_API_KEY=<a key> python eval/run_eval.py --gateway http://127.0.0.1:9000
  EVAL_API_KEY=<a key> python eval/run_eval.py --gateway http://<ALB_DNS> --repeat 3
  EVAL_API_KEY=<a key> python eval/run_eval.py --long 30 --strategies recent,hybrid

Requests are sent one at a time on purpose, so the numbers measure the
strategy, not a queue we created ourselves.
"""
import argparse
import asyncio
import csv
import json
import os
import statistics
import sys
import time
from pathlib import Path

# Let this script import the app's own code (same history logic as the service).
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app import config  # noqa: E402
from app.context import build_context  # noqa: E402
from app.gateway_client import GatewayClient  # noqa: E402

HERE = Path(__file__).resolve().parent


def parse_strategy(name: str):
    """Strategy name -> (memory strategy, max_turns).

    'recent' or 'full' -> ("recent", None), 'last4' -> ("recent", 4),
    'hybrid' -> ("hybrid", None).
    """
    if name in ("recent", "full"):
        return "recent", None
    if name == "hybrid":
        return "hybrid", None
    if name.startswith("last") and name[4:].isdigit():
        return "recent", int(name[4:])
    raise ValueError("unknown strategy: " + name)


def build_history(case: dict, small_talk: list, long_turns: int = 0) -> list:
    """The scripted (question, answer) pairs that come before the final question.

    long_turns > 0 replaces the case's own number of small-talk turns. The 8
    scripted pairs are reused in rounds, tagged "(round k)" so no two are equal.
    """
    turns = [(case["fact"], "Got it, I will remember that.")]
    n = long_turns or case["small_talk_turns"]
    for i in range(n):
        q, a = small_talk[i % len(small_talk)]
        if i >= len(small_talk):
            tag = " (round {})".format(i // len(small_talk) + 1)
            q, a = q + tag, a + tag
        turns.append((q, a))
    return turns


async def run_one(gateway: GatewayClient, api_key: str, messages: list) -> dict:
    """Send one request and time it, like the browser would see it."""
    start = time.monotonic()
    first = None
    text = []
    outcome, error = "failed", "no_events"
    async for ev in gateway.stream_chat(messages, api_key, config.MAX_OUTPUT_TOKENS):
        if ev.kind == "delta":
            if first is None:
                first = (time.monotonic() - start) * 1000
            text.append(ev.text)
        elif ev.kind == "done":
            outcome, error = "complete", ""
        elif ev.kind == "error":
            outcome, error = "failed", ev.error
    return {
        "outcome": outcome,
        "error": error,
        "answer": "".join(text),
        "ttft_ms": round(first, 1) if first is not None else None,
        "total_ms": round((time.monotonic() - start) * 1000, 1),
    }


def pct(values, p):
    """The p-th percentile (p=50 is the median)."""
    if not values:
        return None
    values = sorted(values)
    k = max(0, min(len(values) - 1, round(p / 100 * len(values) + 0.5) - 1))
    return values[k]


async def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--gateway", default=os.getenv("GATEWAY_URL", "http://127.0.0.1:9000"))
    parser.add_argument("--strategies", default="recent,hybrid,last4")
    parser.add_argument("--long", type=int, default=0, help="use this many small-talk turns in every case")
    parser.add_argument("--repeat", type=int, default=1, help="run every case this many times")
    parser.add_argument("--out", default="", help="CSV file for the raw results")
    args = parser.parse_args()

    api_key = os.getenv("EVAL_API_KEY", "")
    if not api_key:
        sys.exit("Set EVAL_API_KEY to one of the test users' keys.")

    data = json.loads((HERE / "cases.json").read_text())
    strategies = [s.strip() for s in args.strategies.split(",") if s.strip()]
    gateway = GatewayClient(args.gateway)
    rows = []

    print("Gateway: {}   strategies: {}   cases: {}   repeat: {}   small talk: {}".format(
        args.gateway, ", ".join(strategies), len(data["cases"]), args.repeat,
        args.long or "per case"))

    for rep in range(1, args.repeat + 1):
        for case in data["cases"]:
            history = build_history(case, data["small_talk"], args.long)
            for strategy in strategies:
                memory, max_turns = parse_strategy(strategy)
                plan = build_context(
                    history, case["question"], config.MESSAGES_TOKEN_BUDGET, max_turns, strategy=memory
                )
                result = await run_one(gateway, api_key, plan.messages)
                answer = result["answer"].lower()
                correct = result["outcome"] == "complete" and any(w in answer for w in case["expected"])
                rows.append({
                    "repeat": rep,
                    "case": case["id"],
                    "paraphrase": bool(case.get("paraphrase")),
                    "strategy": strategy,
                    "history_turns": plan.turns_used,
                    "recalled_turns": plan.recalled_turns,
                    "fact_was_sent": any(m["content"] == case["fact"] for m in plan.messages),
                    "est_input_tokens": plan.estimated_tokens,
                    "outcome": result["outcome"],
                    "error": result["error"],
                    "correct": correct,
                    "ttft_ms": result["ttft_ms"],
                    "total_ms": result["total_ms"],
                    "answer": result["answer"][:200],
                })
                print("  rep {} {:<12} {:<6} turns={:<2} fact_sent={:<5} tokens~{:<4} {:<8} correct={} ttft={}ms".format(
                    rep, case["id"], strategy, plan.turns_used, str(rows[-1]["fact_was_sent"]),
                    plan.estimated_tokens, result["outcome"], correct, result["ttft_ms"]))

    await gateway.close()

    # ---- Summary table: one line per strategy (and per case kind) ----
    print("\n{:<8} {:<10} {:>4} {:>9} {:>10} {:>9} {:>11} {:>10} {:>10}".format(
        "strategy", "cases", "n", "success", "fact sent", "recall", "tokens~p50", "ttft p50", "total p50"))
    kinds = [("keyword", False), ("paraphrase", True)]
    for strategy in strategies:
        for kind, para in kinds:
            mine = [r for r in rows if r["strategy"] == strategy and r["paraphrase"] == para]
            if not mine:
                continue
            ok = [r for r in mine if r["outcome"] == "complete"]
            ttfts = [r["ttft_ms"] for r in ok if r["ttft_ms"] is not None]
            print("{:<8} {:<10} {:>4} {:>8.0f}% {:>9.0f}% {:>8.0f}% {:>11} {:>8}ms {:>8}ms".format(
                strategy,
                kind,
                len(mine),
                100 * len(ok) / len(mine),
                100 * sum(r["fact_was_sent"] for r in mine) / len(mine),
                100 * sum(r["correct"] for r in mine) / len(mine),
                statistics.median([r["est_input_tokens"] for r in mine]),
                pct(ttfts, 50),
                pct([r["total_ms"] for r in ok], 50),
            ))

    out = Path(args.out) if args.out else HERE / "results" / "eval-{}.csv".format(time.strftime("%Y%m%d-%H%M%S"))
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        writer.writeheader()
        writer.writerows(rows)
    print("\nRaw results: {}".format(out))


if __name__ == "__main__":
    asyncio.run(main())
