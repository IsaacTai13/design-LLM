"""Optional calibration against a REAL llama-server (never needed for the done criteria).

Set LLAMA_URL to a running llama-server (for example http://127.0.0.1:8080) to measure:
  - template overhead: tokens the chat template adds around one short user message;
  - TTFT and tokens/s for one short streamed answer;
  - how llama-server rejects a prompt longer than its context: the status and body are saved
    to docs/calibration/upstream-400-body.txt for the next meeting.

Without LLAMA_URL, or when it cannot be reached, every test here is skipped. The numbers go
to docs/calibration/ as text; nothing is asserted about their size.
"""
import json
import os
import time
from pathlib import Path

import httpx
import pytest

ROOT = Path(__file__).resolve().parent.parent
CALIBRATION_DIR = ROOT / "docs" / "calibration"
UPSTREAM_400_BODY = "docs/calibration/upstream-400-body.txt"
LLAMA_URL = os.environ.get("LLAMA_URL", "").strip().rstrip("/")

pytestmark = pytest.mark.skipif(not LLAMA_URL, reason="LLAMA_URL is not set; calibration needs a real llama-server")


@pytest.fixture(scope="module")
def llama():
    try:
        with httpx.Client(base_url=LLAMA_URL, timeout=httpx.Timeout(120.0, connect=3.0)) as client:
            client.get("/health")
            yield client
    except httpx.TransportError as exc:
        pytest.skip("LLAMA_URL {} is not reachable ({})".format(LLAMA_URL, type(exc).__name__))


def _save(name, text):
    CALIBRATION_DIR.mkdir(parents=True, exist_ok=True)
    (CALIBRATION_DIR / name).write_text(text, encoding="utf-8")


def _tokens(client, text):
    r = client.post("/tokenize", json={"content": text})
    r.raise_for_status()
    return len(r.json()["tokens"])


def test_template_overhead(llama):
    content = "hello"
    r = llama.post("/apply-template", json={"messages": [{"role": "user", "content": content}]})
    if r.status_code == 404:
        pytest.skip("this llama-server has no /apply-template")
    r.raise_for_status()
    overhead = _tokens(llama, r.json()["prompt"]) - _tokens(llama, content)
    _save("template-overhead.txt", "template overhead tokens for one user message: {}\n".format(overhead))


def test_ttft_and_speed(llama):
    body = {"messages": [{"role": "user", "content": "Count from one to twenty."}],
            "max_tokens": 64, "stream": True}
    start = time.monotonic()
    first = None
    pieces = 0
    with llama.stream("POST", "/v1/chat/completions", json=body) as resp:
        resp.raise_for_status()
        for line in resp.iter_lines():
            if not line.startswith("data: ") or line == "data: [DONE]":
                continue
            delta = json.loads(line[6:])["choices"][0].get("delta", {})
            if delta.get("content") or delta.get("reasoning_content"):
                pieces += 1
                if first is None:
                    first = time.monotonic()
    end = time.monotonic()
    ttft_ms = None if first is None else round((first - start) * 1000)
    tps = 0.0 if first is None or end <= first else pieces / (end - first)
    _save("ttft.txt", "ttft_ms: {}\nstream pieces: {}\npieces/s after first: {:.1f}\n".format(ttft_ms, pieces, tps))


def test_save_upstream_400_body(llama):
    """Send a prompt far over any small context and keep exactly what llama-server answers."""
    body = {"messages": [{"role": "user", "content": "word " * 200000}], "max_tokens": 1, "stream": False}
    r = llama.post("/v1/chat/completions", json=body)
    _save("upstream-400-body.txt", "status: {}\n\n{}\n".format(r.status_code, r.text))
    assert (ROOT / UPSTREAM_400_BODY).is_file()
