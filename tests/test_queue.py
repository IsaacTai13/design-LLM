"""F4: bounded slots and queue; 503 overloaded when full or after QUEUE_WAIT_MS.

The mock holds every completion until the test releases it, so "4 busy, 4
queued" is a state the test builds and then reads from admission.snapshot().
Waiting uses MockControl.wait_until or threading events, never sleeping.
"""
import ast
import dataclasses
import queue
import threading
import time
from pathlib import Path

import httpx
import pytest

pytest_plugins = ["tests.fixtures_plugin"]

MAIN_PY = Path(__file__).resolve().parent.parent / "services" / "gateway" / "main.py"
HELLO = [{"role": "user", "content": "hello"}]
OVERLOADED = {"error": "overloaded"}


def _until(predicate, timeout=10.0):
    pause = threading.Event()
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() > deadline:
            return bool(predicate())
        pause.wait(0.02)
    return True


@pytest.fixture
def gw(mock_llama, gateway):
    """Fresh gateway state; ``gw.setup(**settings)`` rebuilds it with other queue settings."""
    m = gateway.module
    ctl = mock_llama.control

    class Fx:
        def setup(self, **changes):
            # a quota far above what these tests use, so no request is stopped by 429 first
            changes.setdefault("quota_tokens_per_min", 1_000_000)
            self.state = m.build_state(dataclasses.replace(m.load_settings(), **changes))
            m.app.state.gw = self.state
            return self

        def counts(self):
            snap = self.state.admission.snapshot()
            return snap.busy, snap.queued

        def used(self, key="key-alice"):
            return self.state.ledger.used(self.state.keys.identify(key).key_id)

        def post(self, key="key-alice", max_tokens=16, **extra):
            with httpx.Client(base_url=gateway.base_url, timeout=30) as c:
                return c.post("/v1/chat", json={"messages": HELLO, "max_tokens": max_tokens, **extra},
                              headers={"X-API-Key": key})

        def post_bg(self, results, n, key="key-alice"):
            threads = [threading.Thread(target=lambda: results.put(self.post(key)), daemon=True) for _ in range(n)]
            for t in threads:
                t.start()
            return threads

    fx = Fx()
    fx.ctl = ctl
    fx.m = m
    fx.base_url = gateway.base_url
    ctl.mode = "hold"
    fx.setup()
    yield fx
    ctl.release(10_000)


def _completions(ctl):
    return len([r for r in ctl.requests_seen if r["path"] == "/v1/chat/completions"])


def _assert_overloaded(r):
    assert r.status_code == 503, r.text
    assert r.headers["content-type"].startswith("application/json")
    assert r.json() == OVERLOADED


def test_ninth_request_rejected_fast(gw):
    gw.setup(queue_wait_ms=30_000)
    results = queue.Queue()
    threads = gw.post_bg(results, 8)
    assert _until(lambda: gw.counts() == (4, 4)), gw.counts()
    assert gw.ctl.wait_until(lambda: gw.ctl.in_flight == 4)
    assert results.empty()  # none of the 8 was rejected
    start = time.monotonic()
    _assert_overloaded(gw.post("key-bob"))
    assert time.monotonic() - start < 1.0
    assert _completions(gw.ctl) == 4  # the rejected request never reached the model
    gw.ctl.release(8)
    got = [results.get(timeout=30) for _ in threads]
    assert [r.status_code for r in got] == [200] * 8
    # busy is never reported as an upstream failure (502) or a timeout (504)
    assert not [r for r in got if r.status_code in (502, 504) or "timeout" in r.text]
    assert _until(lambda: gw.counts() == (0, 0)), gw.counts()
    gw.ctl.mode = "auto"
    assert gw.post().status_code == 200


def test_queue_wait_timeout(gw):
    results = queue.Queue()
    threads = gw.post_bg(results, 4)
    assert _until(lambda: gw.counts() == (4, 0)), gw.counts()
    start = time.monotonic()
    _assert_overloaded(gw.post("key-bob"))
    assert 0.3 <= time.monotonic() - start < 1.0  # waited about QUEUE_WAIT_MS=500
    assert gw.counts() == (4, 0)
    gw.ctl.release(4)
    assert [results.get(timeout=30).status_code for _ in threads] == [200] * 4


def test_queue_settings_follow_env(gw, monkeypatch):
    monkeypatch.setenv("GATEWAY_SLOTS", "2")
    monkeypatch.setenv("MAX_QUEUE", "1")
    monkeypatch.setenv("QUEUE_WAIT_MS", "30000")
    settings = gw.m.load_settings()
    assert (settings.gateway_slots, settings.max_queue, settings.queue_wait_ms) == (2, 1, 30000)
    gw.setup(gateway_slots=2, max_queue=1, queue_wait_ms=30000)
    results = queue.Queue()
    threads = gw.post_bg(results, 3)
    assert _until(lambda: gw.counts() == (2, 1)), gw.counts()
    _assert_overloaded(gw.post("key-bob"))
    gw.ctl.release(3)
    assert [results.get(timeout=30).status_code for _ in threads] == [200] * 3


def test_rejected_503_not_charged(gw):
    gw.setup(queue_wait_ms=30_000)
    gw.ctl.mode = "auto"
    assert gw.post("key-bob").status_code == 200
    before = gw.used("key-bob")
    gw.ctl.mode = "hold"
    results = queue.Queue()
    threads = gw.post_bg(results, 8)
    assert _until(lambda: gw.counts() == (4, 4)), gw.counts()
    _assert_overloaded(gw.post("key-bob"))
    assert gw.used("key-bob") == before
    _assert_overloaded(gw.post("key-bob", stream=True))
    assert gw.used("key-bob") == before
    gw.ctl.release(8)
    assert [results.get(timeout=30).status_code for _ in threads] == [200] * 8


def test_upstream_error_restores_state(gw):
    gw.ctl.mode = "auto"
    assert gw.post().status_code == 200
    before = gw.used()
    gw.ctl.fail_status = 500
    r = gw.post(max_tokens=200)
    assert r.status_code >= 500 and "overloaded" not in r.text
    assert gw.used() == before and gw.counts() == (0, 0)
    rs = gw.post(max_tokens=200, stream=True)
    assert rs.status_code == 200 and '"error": "upstream"' in rs.text
    assert _until(lambda: gw.used() == before and gw.counts() == (0, 0))
    gw.ctl.fail_status = None
    assert gw.post().status_code == 200
    assert _until(lambda: gw.counts() == (0, 0))
    before = gw.used()
    # the mock sends one token, then drops the connection mid-answer
    gw.ctl.hold_after_tokens = 1
    gw.ctl.break_next = True
    r = gw.post(max_tokens=200)
    assert r.status_code >= 500 and "overloaded" not in r.text
    assert gw.ctl.wait_until(lambda: gw.ctl.upstream_disconnects >= 1)
    assert _until(lambda: gw.used() == before and gw.counts() == (0, 0))
    gw.ctl.break_next = True
    rs = gw.post(max_tokens=200, stream=True)
    assert rs.status_code == 200 and '"error": "upstream"' in rs.text
    assert _until(lambda: gw.used() == before and gw.counts() == (0, 0))
    gw.ctl.hold_after_tokens = None
    assert gw.post().status_code == 200
    assert _until(lambda: gw.counts() == (0, 0))


def test_stream_no_200_before_admission(gw):
    gw.setup(queue_wait_ms=30_000, max_queue=1)
    results = queue.Queue()
    threads = gw.post_bg(results, 4)
    assert _until(lambda: gw.counts() == (4, 0)), gw.counts()
    events = queue.Queue()

    def stream():
        with httpx.Client(base_url=gw.base_url, timeout=30) as c:
            with c.stream("POST", "/v1/chat", json={"messages": HELLO, "max_tokens": 16, "stream": True},
                          headers={"X-API-Key": "key-bob"}) as r:
                events.put((r.status_code, r.headers["content-type"]))
                events.put(r.read().decode())

    threads.append(threading.Thread(target=stream, daemon=True))
    threads[-1].start()
    assert _until(lambda: gw.counts() == (4, 1)), gw.counts()
    with pytest.raises(queue.Empty):
        events.get(timeout=0.3)  # still queued: no response headers yet
    # queue now full: a stream rejected in the queue gets a JSON 503, not 200 + SSE
    rejected = gw.post("key-bob", stream=True)
    _assert_overloaded(rejected)
    assert "data:" not in rejected.text
    gw.ctl.release(5)
    status, ctype = events.get(timeout=30)
    assert status == 200 and ctype.startswith("text/event-stream")
    assert '"type": "done"' in events.get(timeout=30)
    for _ in range(4):
        assert results.get(timeout=30).status_code == 200
    assert _until(lambda: gw.counts() == (0, 0))


def test_single_release_point():
    """ledger.settle(, ledger.refund_all( and slot .release( live only in Ticket.close."""
    tree = ast.parse(MAIN_PY.read_text(encoding="utf-8"))
    scopes = []  # (owner, function node) for top-level functions and methods
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            scopes.append(("<module>", node))
        elif isinstance(node, ast.ClassDef):
            scopes += [(node.name, f) for f in node.body if isinstance(f, (ast.FunctionDef, ast.AsyncFunctionDef))]
    places = set()
    for owner, fn in scopes:
        for call in ast.walk(fn):
            if not (isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute)):
                continue
            attr = call.func.attr
            if attr == "release" or (attr in ("settle", "refund_all") and "ledger" in ast.unparse(call.func.value)):
                places.add((owner, fn.name))
    assert places == {("Ticket", "close")}
