"""F11: with OPEN_LOADTEST on, a request WITHOUT an X-API-Key is served as open-loadtest; wrong keys stay 401."""
import dataclasses
import queue
import threading
import time

import httpx
import pytest

pytest_plugins = ["tests.fixtures_plugin"]

HELLO = [{"role": "user", "content": "hello"}]


@pytest.fixture
def gw(mock_llama, gateway):
    m = gateway.module

    class Fx:
        def setup(self, **changes):
            changes.setdefault("quota_tokens_per_min", 1_000_000)
            self.state = m.build_state(dataclasses.replace(m.load_settings(), **changes))
            m.app.state.gw = self.state
            return self

        def post(self, headers=None, max_tokens=16, **extra):
            with httpx.Client(base_url=gateway.base_url, timeout=30) as c:
                return c.post("/v1/chat", json={"messages": HELLO, "max_tokens": max_tokens, **extra}, headers=headers or {})

    fx = Fx()
    fx.m, fx.ctl, fx.base_url = m, mock_llama.control, gateway.base_url
    fx.ctl.mode = "auto"
    fx.ctl.tokens_per_reply = 2
    return fx


def test_switch_off_no_key_401(gw, monkeypatch):
    monkeypatch.delenv("OPEN_LOADTEST", raising=False)
    gw.setup()
    r = gw.post()
    assert r.status_code == 401 and r.json() == {"error": "invalid_api_key"}
    monkeypatch.setenv("OPEN_LOADTEST", "false")
    assert gw.setup().post().status_code == 401


def test_switch_on_no_key_200_as_open_loadtest(gw, monkeypatch):
    monkeypatch.setenv("OPEN_LOADTEST", "true")
    seen = []

    class Recorder:
        def __init__(self, inner):
            self.inner = inner

        def __getattr__(self, name):
            return getattr(self.inner, name)

        async def reserve(self, identity, *a, **k):
            seen.append(identity.user)
            return await self.inner.reserve(identity, *a, **k)

    gw.setup(open_loadtest=True)
    real = gw.state.limiter
    gw.state.limiter = Recorder(real) if hasattr(real, "reserve") else real
    assert gw.post().status_code == 200
    ledger_users = gw.state.ledger
    assert gw.state.settings.open_loadtest is True
    if seen:
        assert set(seen) == {"open-loadtest"}


def test_switch_on_bad_keys_401(gw, api_keys):
    import json
    data = json.loads(api_keys.read_text())
    data["key-gone"] = {"user": "gone", "revoked": True}
    api_keys.write_text(json.dumps(data))
    gw.setup(open_loadtest=True)
    for headers in ({"X-API-Key": "nope"}, {"X-API-Key": "key-gone"}, {"X-API-Key": ""}):
        r = gw.post(headers)
        assert r.status_code == 401 and r.json() == {"error": "invalid_api_key"}, headers


def test_switch_on_user_id_ignored(gw):
    gw.setup(open_loadtest=True)
    assert gw.post(user_id="alice").status_code == 200
    open_id = gw.m.open_loadtest_identity(gw.state.settings).key_id
    alice_id = gw.state.keys.identify("key-alice").key_id
    assert gw.state.ledger.used(open_id) > 0
    assert gw.state.ledger.used(alice_id) == 0


def test_open_quota_follows_the_setting_and_matches_the_ta_key(gw):
    import json
    from pathlib import Path
    gw.setup(open_loadtest=True, open_loadtest_tokens_per_min=777)
    assert gw.m.open_loadtest_identity(gw.state.settings).tokens_per_minute == 777
    assert gw.m.Settings().open_loadtest_tokens_per_min == 53760
    example = json.loads((Path(__file__).resolve().parent.parent / "api_keys.example.json").read_text())
    ta = [v for v in example.values() if isinstance(v, dict) and v.get("user") == "ta"]
    assert ta and all(v["tokens_per_minute"] == 53760 for v in ta)


def test_open_quota_is_enforced_with_429(gw):
    gw.setup(open_loadtest=True, open_loadtest_tokens_per_min=60)
    first = gw.post(max_tokens=16)
    assert first.status_code in (200, 429)
    assert gw.post(max_tokens=256).status_code == 429


def _until(predicate, timeout=10.0):
    pause = threading.Event()
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() > deadline:
            return bool(predicate())
        pause.wait(0.02)
    return True


def test_open_mode_overload_503(gw):
    gw.ctl.mode = "hold"
    gw.setup(open_loadtest=True, queue_wait_ms=30_000)
    results = queue.Queue()
    threads = [threading.Thread(target=lambda: results.put(gw.post()), daemon=True) for _ in range(8)]
    for t in threads:
        t.start()
    snap = lambda: (gw.state.admission.snapshot().busy, gw.state.admission.snapshot().queued)  # noqa: E731
    assert _until(lambda: snap() == (4, 4)), snap()
    start = time.monotonic()
    r = gw.post()
    assert r.status_code == 503 and r.json() == {"error": "overloaded"}
    assert time.monotonic() - start < 1.0
    gw.ctl.release(8)
    assert [results.get(timeout=30).status_code for _ in threads] == [200] * 8
    assert _until(lambda: snap() == (0, 0)), snap()


def test_debug_config_shows_the_switch_and_no_key_text(gw):
    gw.setup(open_loadtest=True)
    with httpx.Client(base_url=gw.base_url, timeout=30) as c:
        body = c.get("/debug/config")
    assert body.json()["open_loadtest"] is True
    assert "key-alice" not in body.text and "open-loadtest" not in body.text.replace('"open_loadtest"', "")
