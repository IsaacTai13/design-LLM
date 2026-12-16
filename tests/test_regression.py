"""The teacher's gateway, unchanged, keeps its JSON, SSE and /debug behaviour through the mock."""
import json

import httpx

pytest_plugins = ["tests.fixtures_plugin"]

SPEC_JSON_FIELDS = ["text", "blocked", "output_tokens", "thinking_tokens", "ttft_ms", "total_ms", "tokens_per_second"]
HELLO = [{"role": "user", "content": "hello"}]


def _events(lines):
    return [json.loads(line[5:]) for line in lines if line.startswith("data:") and line[5:].strip()]


def test_json_fields(mock_llama, client):
    ctl = mock_llama.control
    ctl.mode = "auto"
    ctl.tokens_per_reply = 4
    r = client.post("/v1/chat", json={"messages": HELLO, "max_tokens": 16})
    assert r.status_code == 200, r.text
    body = r.json()
    for field in SPEC_JSON_FIELDS:
        assert field in body
    assert body["blocked"] is False
    assert body["output_tokens"] == 4
    assert body["text"]


def test_sse_events(mock_llama, client):
    ctl = mock_llama.control
    ctl.mode = "auto"
    ctl.tokens_per_reply = 3
    with client.stream("POST", "/v1/chat", json={"messages": HELLO, "max_tokens": 16, "stream": True}) as r:
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("text/event-stream")
        events = _events(list(r.iter_lines()))
    types = [e["type"] for e in events]
    assert types[0] == "delta" and types[-1] == "done"
    assert types.count("delta") == 3
    assert events[-1]["output_tokens"] == 3


def test_debug_slots(mock_llama, client):
    r = client.get("/debug/slots")
    assert r.status_code == 200
    assert r.json() == httpx.get(mock_llama.base_url + "/slots").json()


def test_debug_config(client):
    r = client.get("/debug/config")
    assert r.status_code == 200
    cfg = r.json()
    assert "safety_mode" in cfg and "inference_read_timeout_s" in cfg
    assert "key-alice" not in r.text and "key-bob" not in r.text
