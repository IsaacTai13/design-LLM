# Teacher's Break Scenario C (ALB idle timeout) with max_tokens=256. See docs/break_test/teacher-scenarios-2026-12-17.md.
# Why a copy: the teacher's `run C` asks for 512 tokens, but our Gateway caps output at 256 (max_tokens_limit),
# so the original script gets 400 on every request. We keep the rest of the logic the same: two non-streaming
# and two streaming requests for the same long essay, printing status, first byte and total time.
# Run: ALB_DNS=<dns> uv run --with httpx python scripts/break_tests/c_idle_timeout.py
import asyncio, json, os, time
import httpx

URL = "http://" + os.environ["ALB_DNS"]
PROMPT = "Write a long, detailed essay about the history of the internet, at least 800 words."
BODY = {"messages": [{"role": "user", "content": PROMPT}], "max_tokens": 256, "user_id": "scenario-c"}


async def main():
    async with httpx.AsyncClient(timeout=httpx.Timeout(300.0)) as client:
        for n in range(2):
            t = time.time()
            r = await client.post(URL + "/v1/chat", json=dict(BODY, stream=False))
            print("non-stream #{}: status={} after {:.1f}s".format(n + 1, r.status_code, time.time() - t), flush=True)
        for n in range(2):
            t = time.time(); first = None; done = None; status = None
            try:
                async with client.stream("POST", URL + "/v1/chat", json=dict(BODY, stream=True)) as r:
                    status = r.status_code
                    async for line in r.aiter_lines():
                        if not line.startswith("data: "):
                            continue
                        if first is None:
                            first = time.time() - t
                        ev = json.loads(line[6:])
                        if ev.get("type") in ("done", "error"):
                            done = ev
            except httpx.HTTPError as exc:
                done = {"type": "cut: " + type(exc).__name__}
            print("stream     #{}: status={} first_byte={:.1f}s total={:.1f}s final_event={}".format(
                n + 1, status, first or -1, time.time() - t, done.get("type") if done else "none (connection cut)"), flush=True)


asyncio.run(main())
