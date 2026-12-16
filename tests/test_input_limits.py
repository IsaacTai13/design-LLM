"""F2: max_tokens must be 1-256 and the input at most 1,536 tokens, else 400 context_overflow."""
from pathlib import Path

import httpx

pytest_plugins = ["tests.fixtures_plugin"]

HELLO = [{"role": "user", "content": "hello"}]
ROOT = Path(__file__).resolve().parent.parent


def _body(**extra):
    body = {"messages": HELLO, "max_tokens": 16}
    body.update(extra)
    return body


def _completions(ctl):
    return [r for r in ctl.requests_seen if r["path"] == "/v1/chat/completions"]


def _auto(ctl):
    ctl.mode = "auto"
    ctl.tokens_per_reply = 2


def test_max_tokens_range_gives_400_not_422(mock_llama, client):
    _auto(mock_llama.control)
    for mt in (0, 257, 1000):
        for stream in (False, True):
            r = client.post("/v1/chat", json=_body(max_tokens=mt, stream=stream))
            assert r.status_code == 400 and r.json() == {"error": "context_overflow"}
    assert mock_llama.control.requests_seen == []
    for mt in (1, 256):
        assert client.post("/v1/chat", json=_body(max_tokens=mt)).status_code == 200
    assert len(_completions(mock_llama.control)) == 2


def test_input_limit_with_default_estimate(mock_llama, client):
    _auto(mock_llama.control)
    ok = client.post("/v1/chat", json=_body(messages=[{"role": "user", "content": "中" * 1532}]))
    assert ok.status_code == 200
    mock_llama.control.reset()
    r = client.post("/v1/chat", json=_body(messages=[{"role": "user", "content": "中" * 1533}]))
    assert r.status_code == 400 and r.json() == {"error": "context_overflow"}
    assert mock_llama.control.requests_seen == []


def test_injected_counter_boundary_and_order(mock_llama, gateway):
    _auto(mock_llama.control)
    m = gateway.module
    seen = []

    def fixed(n):
        async def counter(messages):
            seen.append(n)
            return n
        return counter

    with httpx.Client(base_url=gateway.base_url, headers={"X-API-Key": "key-alice"}, timeout=30) as c:
        m.app.state.gw = m.build_state(m.load_settings(), count_tokens=fixed(1536))
        assert c.post("/v1/chat", json=_body()).status_code == 200
        m.app.state.gw = m.build_state(m.load_settings(), count_tokens=fixed(1537))
        mock_llama.control.reset()
        r = c.post("/v1/chat", json=_body())
        assert r.status_code == 400 and r.json() == {"error": "context_overflow"}
        assert mock_llama.control.requests_seen == []
        c.post("/v1/chat", json=_body(max_tokens=0))
    assert seen == [1536, 1537]
