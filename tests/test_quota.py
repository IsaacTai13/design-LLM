"""F3: each API key has a per-minute token quota; over it -> 429 rate_limited, other keys unaffected.

Shared setup: quota 300 per key, a fake counter that always says 20 input
tokens, and a fake clock, both injected through build_state (no sleeping).
"""
import dataclasses
import queue
import threading

import httpx
import pytest

pytest_plugins = ["tests.fixtures_plugin"]

QUOTA = 300
FAKE_INPUT = 20
HELLO = [{"role": "user", "content": "hello"}]
RATE_LIMITED = {"error": "rate_limited"}


class FakeClock:
    def __init__(self, t):
        self.t = float(t)

    def __call__(self):
        return self.t


async def fake_counter(messages):
    return FAKE_INPUT


@pytest.fixture
def quota(mock_llama, gateway):
    """Gateway state with quota 300, fake counter and fake clock at t=610 (window [600, 660))."""
    m = gateway.module
    clock = FakeClock(610)
    settings = dataclasses.replace(m.load_settings(), quota_tokens_per_min=QUOTA)
    state = m.build_state(settings, clock=clock, count_tokens=fake_counter)
    m.app.state.gw = state
    ctl = mock_llama.control
    ctl.mode = "auto"
    ctl.tokens_per_reply = 4

    def used(raw):
        return state.ledger.used(state.keys.identify(raw).key_id)

    def post(max_tokens, key="key-alice", **extra):
        body = {"messages": HELLO, "max_tokens": max_tokens, **extra}
        headers = {} if key is None else {"X-API-Key": key}
        with httpx.Client(base_url=gateway.base_url, timeout=30) as c:
            return c.post("/v1/chat", json=body, headers=headers)

    def post_bg(results, max_tokens, key="key-alice"):
        t = threading.Thread(target=lambda: results.put(post(max_tokens, key=key)), daemon=True)
        t.start()
        return t

    return dataclasses.make_dataclass("Q", ["m", "state", "clock", "ctl", "used", "post", "post_bg"])(
        m, state, clock, ctl, used, post, post_bg)


def _completions(ctl):
    return [r for r in ctl.requests_seen if r["path"] == "/v1/chat/completions"]


def test_concurrent_two_only_one_passes(quota):
    quota.ctl.mode = "hold"
    results = queue.Queue()
    threads = [quota.post_bg(results, max_tokens=256), quota.post_bg(results, max_tokens=256)]
    first = results.get(timeout=15)
    assert first.status_code == 429 and first.json() == RATE_LIMITED
    assert quota.ctl.wait_until(lambda: quota.ctl.in_flight == 1)
    assert quota.used("key-alice") == 256 + FAKE_INPUT
    quota.ctl.release(1)
    for t in threads:
        t.join(timeout=15)
    assert results.get(timeout=15).status_code == 200
    assert len(_completions(quota.ctl)) == 1


@pytest.mark.parametrize("stream", [False, True])
def test_refund_difference(quota, stream):
    quota.ctl.tokens_per_reply = 50
    assert quota.post(max_tokens=150, stream=stream).status_code == 200
    assert quota.ctl.wait_until(lambda: quota.used("key-alice") == FAKE_INPUT + 50)
    assert quota.post(max_tokens=150, stream=stream).status_code == 200
    assert quota.ctl.wait_until(lambda: quota.used("key-alice") == 2 * (FAKE_INPUT + 50))


def test_window_reset(quota):
    quota.ctl.tokens_per_reply = 200
    assert quota.post(max_tokens=256).status_code == 200
    r = quota.post(max_tokens=256)
    assert r.status_code == 429 and r.json() == RATE_LIMITED
    quota.clock.t += 60
    assert quota.used("key-alice") == 0
    assert quota.post(max_tokens=256).status_code == 200


def test_other_key_unaffected(quota):
    quota.ctl.mode = "hold"
    results = queue.Queue()
    threads = [quota.post_bg(results, max_tokens=256, key="key-alice")]
    assert quota.ctl.wait_until(lambda: quota.ctl.in_flight == 1)
    r = quota.post(max_tokens=256, key="key-alice")
    assert r.status_code == 429 and r.json() == RATE_LIMITED
    threads.append(quota.post_bg(results, max_tokens=256, key="key-bob"))
    assert quota.ctl.wait_until(lambda: quota.ctl.in_flight == 2)
    quota.ctl.release(2)
    for t in threads:
        t.join(timeout=15)
    assert sorted(results.get(timeout=15).status_code for _ in threads) == [200, 200]


def test_rejected_requests_not_charged(quota):
    before = {k: quota.used(k) for k in ("key-alice", "key-bob")}
    assert quota.post(max_tokens=16, key=None).status_code == 401
    assert quota.post(max_tokens=1000, key="key-nobody").status_code == 401
    assert quota.post(max_tokens=0).status_code == 400
    assert quota.post(max_tokens=257).status_code == 400
    assert {k: quota.used(k) for k in before} == before
    assert _completions(quota.ctl) == []


def test_body_user_id_does_not_move_quota(quota):
    quota.ctl.tokens_per_reply = 256
    assert quota.post(max_tokens=256, key="key-alice", user_id="bob").status_code == 200
    assert quota.used("key-alice") == FAKE_INPUT + 256
    assert quota.used("key-bob") == 0
    assert quota.post(max_tokens=16, key="key-alice", user_id="bob").status_code == 429
    assert quota.post(max_tokens=256, key="key-bob").status_code == 200


def test_upstream_failure_refunds_all_and_stale_settle_is_noop(quota):
    quota.ctl.fail_status = 500
    assert quota.post(max_tokens=200).status_code >= 500
    assert quota.used("key-alice") == 0
    ledger = quota.state.ledger
    alice = quota.state.keys.identify("key-alice")
    res = ledger.reserve(alice, 150, FAKE_INPUT)
    quota.clock.t += 60
    ledger.settle(alice, res, 50)
    assert quota.used("key-alice") == 0


def test_default_quota_and_env_override(gateway, monkeypatch):
    m = gateway.module
    monkeypatch.delenv("QUOTA_TOKENS_PER_MIN", raising=False)
    assert m.load_settings().quota_tokens_per_min == 10000
    monkeypatch.setenv("QUOTA_TOKENS_PER_MIN", "300")
    assert m.load_settings().quota_tokens_per_min == 300
