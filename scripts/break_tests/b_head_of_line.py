# Teacher's Break Scenario B (head-of-line blocking) with 70 log lines instead of 150. See docs/break_test/teacher-scenarios-2026-12-17.md.
# Why a copy: the teacher's long prompt is about 2,900 real tokens, but our Gateway refuses input above 1,536 tokens
# (max_input_tokens), so the original gets 400. 70 lines are about 1,400 tokens: accepted, and they still fit the default
# 2,048-token slot (inference_ctx 8192 / 4 slots), so no model restart is needed. Everything else is the teacher's code.
# Run: ALB_DNS=<dns> uv run --with httpx python scripts/break_tests/b_head_of_line.py
import asyncio, os, time, uuid
import httpx

LONG_PROMPT_LINES = 70


def base_url():
    return "http://" + os.environ["ALB_DNS"]


async def run_b(same_prompt=False):
    """Fire long prompts (about 2,900 real tokens each) for 60 seconds.

    By default every long prompt is UNIQUE: it starts with a random run id and
    its own request number, so llama-server's prompt cache (in the slots AND
    in host RAM) can never match it, and every request pays a full prefill.
    With identical prompts, a repeated prompt is served from the cache in a
    fraction of a second and the scenario shows no blocking at all.
    Use --same-prompt to see the cached behavior for comparison."""
    url = base_url()
    run_id = uuid.uuid4().hex[:8]
    filler = (
        "The following is a log excerpt from a distributed system. Each line records "
        "a request id, a latency in milliseconds and a status code. "
    )
    lines = ["req-{:05d} latency={}ms status=200".format(i, 40 + (i * 7) % 300) for i in range(LONG_PROMPT_LINES)]
    long_prompt = filler + "\n".join(lines) + "\nSummarize the latency distribution in two sentences."
    print("Long prompt: {} characters, chars/4 estimate {} tokens; real count is about {} tokens.".format(
        len(long_prompt), len(long_prompt) // 4, 19 * LONG_PROMPT_LINES + 40))
    print("Prompts: {}".format(
        "IDENTICAL (cache will absorb repeats)" if same_prompt else "unique per request (run id {})".format(run_id)))

    def prompt_for(i):
        if same_prompt:
            return long_prompt
        # The unique part must come FIRST: caches match on the longest common
        # prefix, so a difference at the end would still allow a near-full hit.
        return "Log batch {}-{:02d}. ".format(run_id, i) + long_prompt

    async def fire(client, i):
        body = {
            "messages": [{"role": "user", "content": prompt_for(i)}],
            "max_tokens": 64,
            "stream": False,
            "user_id": "scenario-b",
        }
        start = time.time()
        try:
            resp = await client.post(url + "/v1/chat", json=body)
            data = resp.json() if resp.headers.get("content-type", "").startswith("application/json") else {}
            print("long #{:02d}: status={} ttft_ms={} wall={:.1f}s".format(
                i, resp.status_code, data.get("ttft_ms"), time.time() - start))
        except httpx.HTTPError as exc:
            print("long #{:02d}: {} after {:.1f}s".format(i, type(exc).__name__, time.time() - start))

    async with httpx.AsyncClient(timeout=httpx.Timeout(300.0)) as client:
        tasks = []
        for i in range(6):
            tasks.append(asyncio.create_task(fire(client, i)))
            await asyncio.sleep(10)
        await asyncio.gather(*tasks)

asyncio.run(run_b())
