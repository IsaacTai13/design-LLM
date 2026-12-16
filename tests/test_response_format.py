"""F5: the JSON and SSE replies carry exactly the fields of Shared-Specification.md section 2."""
import json

pytest_plugins = ["tests.fixtures_plugin"]

HELLO = [{"role": "user", "content": "hello"}]
JSON_KEYS = {"text", "blocked", "output_tokens", "thinking_tokens", "ttft_ms", "total_ms", "tokens_per_second"}
STAT_KEYS = ("output_tokens", "thinking_tokens", "ttft_ms", "total_ms", "tokens_per_second")


def _number(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def _events(lines):
    return [json.loads(line[5:]) for line in lines if line.startswith("data:") and line[5:].strip()]


def test_json_schema(mock_llama, client):
    ctl = mock_llama.control
    ctl.mode = "auto"
    ctl.tokens_per_reply = 6
    r = client.post("/v1/chat", json={"messages": HELLO, "max_tokens": 16})
    assert r.status_code == 200, r.text
    assert r.headers["content-type"].startswith("application/json")
    body = r.json()
    assert set(body) == JSON_KEYS
    assert isinstance(body["text"], str) and body["text"]
    assert body["blocked"] is False
    assert _int(body["output_tokens"]) and _int(body["thinking_tokens"])
    assert all(_number(body[k]) for k in ("ttft_ms", "total_ms", "tokens_per_second"))
    assert body["output_tokens"] == 6  # the mock's usage.completion_tokens


def test_sse_schema(mock_llama, client):
    ctl = mock_llama.control
    ctl.mode = "auto"
    ctl.tokens_per_reply = 3
    body = {"messages": HELLO, "max_tokens": 16, "stream": True}
    with client.stream("POST", "/v1/chat", json=body) as r:
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("text/event-stream")
        events = _events(list(r.iter_lines()))
    assert [e["type"] for e in events] == ["delta"] * 3 + ["done"]
    assert all(isinstance(e["text"], str) for e in events[:-1])
    done = events[-1]
    assert all(k in done for k in STAT_KEYS)
    assert done["output_tokens"] == 3 and _int(done["thinking_tokens"])
    assert all(_number(done[k]) for k in ("ttft_ms", "total_ms", "tokens_per_second"))

    ctl.fail_status = 500
    with client.stream("POST", "/v1/chat", json=body) as r:
        assert r.headers["content-type"].startswith("text/event-stream")
        events = _events(list(r.iter_lines()))
    types = [e["type"] for e in events]
    assert "error" in types and "delta" not in types
