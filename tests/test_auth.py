"""F2: only callers with a valid X-API-Key are served; identity comes from the key, never the body."""
import hashlib
import json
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


def test_missing_wrong_and_url_keys_get_401(mock_llama, gateway):
    _auto(mock_llama.control)
    with httpx.Client(base_url=gateway.base_url, timeout=30) as c:
        for headers in ({}, {"X-API-Key": ""}, {"X-API-Key": "nope"}, {"X-API-Key": "KEY-ALICE"}):
            r = c.post("/v1/chat", json=_body(), headers=headers)
            assert r.status_code == 401 and r.json() == {"error": "invalid_api_key"}
        r = c.post("/v1/chat?api_key=key-alice", json=_body(stream=True))
        assert r.status_code == 401 and r.json() == {"error": "invalid_api_key"}
    assert mock_llama.control.requests_seen == []


def test_revoked_key_gets_401(mock_llama, gateway, api_keys):
    data = json.loads(api_keys.read_text())
    data["key-gone"] = {"user": "gone", "revoked": True}
    api_keys.write_text(json.dumps(data))
    gw = gateway.module
    gw.app.state.gw = gw.build_state(gw.load_settings())
    with httpx.Client(base_url=gateway.base_url, headers={"X-API-Key": "key-gone"}, timeout=30) as c:
        r = c.post("/v1/chat", json=_body())
    assert r.status_code == 401 and r.json() == {"error": "invalid_api_key"}
    assert mock_llama.control.requests_seen == []


def test_bad_key_beats_bad_max_tokens(mock_llama, gateway):
    with httpx.Client(base_url=gateway.base_url, headers={"X-API-Key": "nope"}, timeout=30) as c:
        r = c.post("/v1/chat", json=_body(max_tokens=1000))
    assert r.status_code == 401


def test_body_user_id_ignored(mock_llama, gateway, capsys):
    _auto(mock_llama.control)
    m = gateway.module
    calls = []

    class Recording(m.RateLimiter):
        async def check(self, req, identity, input_tokens):
            calls.append((identity, input_tokens))
            return None

    async def counter(messages):
        return 37

    m.app.state.gw = m.build_state(m.load_settings(), count_tokens=counter, limiter=Recording())
    with httpx.Client(base_url=gateway.base_url, headers={"X-API-Key": "key-alice"}, timeout=30) as c:
        capsys.readouterr()
        assert c.post("/v1/chat", json=_body(user_id="bob")).status_code == 200
        assert c.post("/v1/chat", json=_body(user_id="bob", stream=True)).status_code == 200
    out = capsys.readouterr().out
    ident, tokens = calls[0]
    assert ident.user == "alice" and tokens == 37
    assert ident.key_id == hashlib.sha256(b"key-alice").hexdigest()[:12]
    assert "key-alice" not in repr(ident)
    users = [json.loads(line)["user_id"] for line in out.splitlines() if '"request_complete"' in line]
    assert users == ["alice", "alice"]


def test_example_key_file_loads(gateway, monkeypatch):
    m = gateway.module
    example = ROOT / "api_keys.example.json"
    data = json.loads(example.read_text())
    monkeypatch.setenv("API_KEYS_FILE", str(example))
    keys = m.build_state(m.load_settings()).keys
    assert any(not e["revoked"] and e.get("tokens_per_minute", 0) >= 53760 for e in data.values())
    for raw, entry in data.items():
        assert (keys.identify(raw) is None) == entry["revoked"]


def test_debug_config_hides_keys(client):
    r = client.get("/debug/config")
    assert r.status_code == 200 and "key-alice" not in r.text and "key-bob" not in r.text
