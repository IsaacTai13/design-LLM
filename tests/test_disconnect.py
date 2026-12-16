"""F5: a client that hangs up mid-request frees its slot at once and pays only for what it got.

Settlement on disconnect: input estimate + tokens received from upstream before
the hang-up; the rest of the reservation goes back.
"""
import dataclasses
import json
import socket
import threading
import time

import httpx
import pytest

pytest_plugins = ["tests.fixtures_plugin"]

HELLO = [{"role": "user", "content": "hello"}]
INPUT = 7
MAX_TOKENS = 64


def _until(predicate, timeout=10.0):
    pause = threading.Event()
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() > deadline:
            return False
        pause.wait(0.02)
    return True


@pytest.fixture
def fx(mock_llama, gateway):
    m = gateway.module

    async def seven(messages):
        return INPUT

    state = m.build_state(dataclasses.replace(m.load_settings(), quota_tokens_per_min=100_000),
                          count_tokens=seven)
    m.app.state.gw = state
    ctl = mock_llama.control
    ctl.reset()

    class Fx:
        pass

    f = Fx()
    f.ctl, f.state, f.gateway = ctl, state, gateway
    f.busy = lambda: state.admission.snapshot().busy
    f.used = lambda: state.ledger.used(state.keys.identify("key-alice").key_id)
    yield f
    ctl.mode = "auto"
    ctl.release(10_000)


def _open(gateway, body):
    data = json.dumps(body).encode()
    head = ("POST /v1/chat HTTP/1.1\r\nHost: 127.0.0.1\r\nX-API-Key: key-alice\r\n"
            "Content-Type: application/json\r\nContent-Length: %d\r\nConnection: close\r\n\r\n" % len(data))
    sock = socket.create_connection(("127.0.0.1", gateway.port), timeout=10)
    sock.sendall(head.encode() + data)
    return sock


def _read_deltas(sock, n):
    buf = b""
    while buf.count(b'"type": "delta"') < n:
        chunk = sock.recv(4096)
        if not chunk:
            break
        buf += chunk
    return buf


def _hang_up(sock):
    sock.shutdown(socket.SHUT_RDWR)
    sock.close()


def _normal_request_settles(f, before):
    f.ctl.mode = "auto"
    r = httpx.post(f.gateway.base_url + "/v1/chat", json={"messages": HELLO, "max_tokens": 16},
                   headers={"X-API-Key": "key-alice"}, timeout=30)
    assert r.status_code == 200, r.text
    assert r.json()["output_tokens"] == 4
    assert _until(lambda: f.busy() == 0)
    assert f.used() == before + INPUT + 4


def test_stream_disconnect(fx):
    ctl = fx.ctl
    # after 5 tokens: charged input + 5
    ctl.mode = "hold"
    ctl.tokens_per_reply = 10
    ctl.hold_after_tokens = 5
    sock = _open(fx.gateway, {"messages": HELLO, "max_tokens": MAX_TOKENS, "stream": True})
    assert _read_deltas(sock, 5).count(b'"type": "delta"') == 5
    assert fx.busy() == 1 and fx.used() == INPUT + MAX_TOKENS
    _hang_up(sock)
    assert ctl.wait_until(lambda: ctl.upstream_disconnects == 1, timeout=5)
    assert _until(lambda: fx.busy() == 0, timeout=5)
    assert _until(lambda: fx.used() == INPUT + 5, timeout=5)
    cfg = httpx.get(fx.gateway.base_url + "/debug/config").json()
    assert cfg["busy"] == 0

    # before the first token: charged input only
    before = fx.used()
    ctl.reset()
    ctl.mode = "hold"
    sock = _open(fx.gateway, {"messages": HELLO, "max_tokens": MAX_TOKENS, "stream": True})
    assert ctl.wait_until(lambda: ctl.in_flight == 1)
    assert _until(lambda: fx.busy() == 1)
    _hang_up(sock)
    assert ctl.wait_until(lambda: ctl.upstream_disconnects == 1, timeout=5)
    assert _until(lambda: fx.busy() == 0, timeout=5)
    assert _until(lambda: fx.used() == before + INPUT, timeout=5)

    _normal_request_settles(fx, fx.used())


def test_nonstream_disconnect(fx):
    ctl = fx.ctl
    ctl.mode = "hold"  # no token until released
    sock = _open(fx.gateway, {"messages": HELLO, "max_tokens": MAX_TOKENS})
    assert ctl.wait_until(lambda: ctl.in_flight == 1)
    assert _until(lambda: fx.busy() == 1)
    assert fx.used() == INPUT + MAX_TOKENS
    _hang_up(sock)
    assert ctl.wait_until(lambda: ctl.upstream_disconnects == 1, timeout=5)
    assert ctl.completed == 0
    assert _until(lambda: fx.busy() == 0, timeout=5)
    assert _until(lambda: fx.used() == INPUT, timeout=5)

    _normal_request_settles(fx, fx.used())
