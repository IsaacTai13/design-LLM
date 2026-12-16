"""F2: the default token estimate and the TOKEN_COUNTER=llama /tokenize counter."""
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


def test_estimate_tokens_rules(gateway):
    m = gateway.module

    def est(*contents):
        return m.estimate_tokens([m.Message(role="user", content=c) for c in contents])

    assert est("我在Northeastern讀書") == 12
    assert est("abc") == 5 and est("abcd") == 6 and est("") == 4
    assert est("こんにちは안녕") == 11
    assert est("abcd", "你好") == 12


def test_llama_counter_uses_tokenize(mock_llama, gateway, monkeypatch):
    _auto(mock_llama.control)
    m = gateway.module
    monkeypatch.setenv("TOKEN_COUNTER", "llama")
    m.app.state.gw = m.build_state(m.load_settings())
    words = " ".join(["a"] * 1600)
    with httpx.Client(base_url=gateway.base_url, headers={"X-API-Key": "key-alice"}, timeout=30) as c:
        assert c.post("/v1/chat", json=_body()).status_code == 200
        r = c.post("/v1/chat", json=_body(messages=[{"role": "user", "content": words}]))
    assert r.status_code == 400 and r.json() == {"error": "context_overflow"}
    assert mock_llama.control.tokenize_calls == 2
