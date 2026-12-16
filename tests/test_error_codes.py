"""F9: 504 timeout only before the first token; every other upstream failure is 502 upstream.

503 stays reserved for overloaded (busy). The mock holds a reply until the test
releases it, so with INFERENCE_READ_TIMEOUT_S=1 a held reply is a read timeout
before the first token; ``hold_after_tokens`` makes it stall after a token.
Waiting uses MockControl.wait_until or threading events, never sleeping.
"""
import dataclasses
import json
import socket
import threading
import time
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from tests.gateway_server import load_gateway_module

pytest_plugins = ["tests.fixtures_plugin"]

TIMEOUT_BODY = {"error": "timeout"}
SSE_TIMEOUT = {"type": "error", "error": "timeout"}
HELLO = [{"role": "user", "content": "hello"}]
CONV_MAIN = Path(__file__).resolve().parent.parent / "services" / "conversation" / "app" / "main.py"


def _until(predicate, timeout=10.0):
    pause = threading.Event()
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() > deadline:
            return bool(predicate())
        pause.wait(0.02)
    return True


def _events(text):
    return [json.loads(line[5:]) for line in text.splitlines() if line.startswith("data:") and line[5:].strip()]


def _errors(events):
    return [e for e in events if e.get("type") == "error"]


def _free_port():
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@pytest.fixture
def short_timeout(monkeypatch):
    monkeypatch.setenv("INFERENCE_READ_TIMEOUT_S", "1")
    monkeypatch.setenv("GATEWAY_SLOTS", "4")


@pytest.fixture
def gw(short_timeout, mock_llama, gateway):
    m = gateway.module
    ctl = mock_llama.control
    m.app.state.gw = m.build_state(dataclasses.replace(m.load_settings(), quota_tokens_per_min=1_000_000))

    class Fx:
        def post(self, stream=False, key="key-alice"):
            with httpx.Client(base_url=gateway.base_url, timeout=30) as c:
                return c.post("/v1/chat", json={"messages": HELLO, "max_tokens": 16, "stream": stream},
                              headers={"X-API-Key": key})

        def config(self):
            return httpx.get(gateway.base_url + "/debug/config", timeout=10).json()

        def used(self, key="key-alice"):
            state = m.app.state.gw
            return state.ledger.used(state.keys.identify(key).key_id)

    fx = Fx()
    fx.ctl, fx.m = ctl, m
    ctl.mode = "hold"
    yield fx
    ctl.release(10_000)


def _assert_upstream_json(r):
    assert r.status_code == 502, r.text
    body = r.json()
    assert body["error"] == "upstream" and "detail" in body, body
    assert "overloaded" not in r.text and "context_overflow" not in r.text and "timeout" not in body["error"]


def _assert_upstream_sse(r):
    assert r.status_code == 200, r.text
    events = _events(r.text)
    errors = _errors(events)
    assert len(errors) == 1, events
    assert errors[0]["error"] == "upstream" and errors[0]["status"] == 502, errors
    assert "context_overflow" not in r.text and "overloaded" not in r.text
    assert events[-1]["type"] == "done", events
    return events


def test_error_code_table(gw):
    m = gw.m
    assert {c.value: m.ERROR_STATUS[c] for c in m.ErrorCode} == {
        "invalid_api_key": 401, "context_overflow": 400, "rate_limited": 429, "overloaded": 503, "timeout": 504,
    }
    r = m.error_response(m.ErrorCode.TIMEOUT)
    assert r.status_code == 504 and json.loads(r.body) == TIMEOUT_BODY


def test_classify_upstream_kinds(gw):
    m, kind = gw.m, gw.m.UpstreamFailure
    assert m.classify_upstream(httpx.ReadTimeout("x"), first_token_seen=False) is kind.TIMEOUT_BEFORE_FIRST_TOKEN
    assert m.classify_upstream(httpx.ReadTimeout("x"), first_token_seen=True) is kind.BROKEN
    assert m.classify_upstream(httpx.ConnectTimeout("x"), first_token_seen=False) is kind.UNREACHABLE
    assert m.classify_upstream(httpx.ConnectError("x"), first_token_seen=False) is kind.UNREACHABLE
    assert m.classify_upstream(httpx.RemoteProtocolError("x"), first_token_seen=False) is kind.BROKEN
    assert m.classify_upstream(None, first_token_seen=False, upstream_status=503) is kind.BAD_STATUS
    statuses = {k: m.UPSTREAM_RENDER[k].status for k in kind}
    assert 503 not in statuses.values()
    assert [k for k, s in statuses.items() if s == 504] == [kind.TIMEOUT_BEFORE_FIRST_TOKEN]


def test_timeout_before_first_token_json(gw):
    cfg = gw.config()
    assert float(cfg["inference_read_timeout_s"]) == 1.0 and cfg["busy"] < cfg["gateway_slots"], cfg
    r = gw.post()
    assert r.status_code == 504, r.text
    assert r.headers["content-type"].startswith("application/json")
    assert r.json() == TIMEOUT_BODY


def test_timeout_before_first_token_sse(gw):
    r = gw.post(stream=True)
    assert r.status_code == 200, r.text
    events = _events(r.text)
    assert _errors(events) == [SSE_TIMEOUT], events
    assert not [e for e in events if e.get("type") == "delta"], events
    assert events[-1]["type"] == "done", events


def test_timeout_releases_slot(gw):
    r = gw.post()
    assert r.status_code == 504 and r.json() == TIMEOUT_BODY, r.text
    assert _until(lambda: gw.config()["busy"] == 0 and gw.used() == 0)
    gw.ctl.mode = "auto"
    assert gw.post().status_code == 200
    assert _until(lambda: gw.config()["busy"] == 0)


def test_stall_mid_stream_is_upstream(gw):
    gw.ctl.hold_after_tokens = 1
    events = _assert_upstream_sse(gw.post(stream=True))
    assert [e["type"] for e in events] == ["delta", "error", "done"], events
    assert SSE_TIMEOUT not in events
    gw.ctl.hold_after_tokens = 1
    _assert_upstream_json(gw.post())


@pytest.mark.parametrize("stream", [False, True])
@pytest.mark.parametrize("setup", [
    {"hold_after_tokens": 1, "break_next": True},
    {"fail_status": 500},
    {"fail_status": 503},
], ids=["reset", "mock500", "mock503"])
def test_upstream_failures_are_502(gw, setup, stream):
    gw.ctl.mode = "auto"
    for attr, value in setup.items():
        setattr(gw.ctl, attr, value)
    r = gw.post(stream=stream)
    assert r.status_code != 503, r.text
    if stream:
        _assert_upstream_sse(r)
    else:
        _assert_upstream_json(r)
    assert _until(lambda: gw.config()["busy"] == 0 and gw.used() == 0)


def test_upstream_400_is_not_context_overflow(gw):
    gw.ctl.mode = "auto"
    gw.ctl.fail_status = 400
    _assert_upstream_json(gw.post())
    _assert_upstream_sse(gw.post(stream=True))


@pytest.mark.parametrize("counter", ["estimate", "llama"])
def test_unreachable_upstream_is_502(short_timeout, api_keys, monkeypatch, counter):
    monkeypatch.setenv("INFERENCE_URL", "http://127.0.0.1:%d" % _free_port())
    monkeypatch.setenv("TOKEN_COUNTER", counter)
    monkeypatch.setenv("EMIT_METRICS", "false")
    m = load_gateway_module("f9_unreachable_%s" % counter)
    with TestClient(m.app) as tc:
        for stream in (False, True):
            r = tc.post("/v1/chat", json={"messages": HELLO, "max_tokens": 16, "stream": stream},
                        headers={"X-API-Key": "key-alice"})
            if stream and counter == "estimate":
                _assert_upstream_sse(r)
            else:  # the llama counter fails before any stream starts
                _assert_upstream_json(r)


def test_conversation_retries_once():
    """Person A's service retries only on context_overflow, once (read as text, never imported)."""
    text = CONV_MAIN.read_text(encoding="utf-8")
    assert 'ev.error == "context_overflow"' in text and "and not retried" in text
