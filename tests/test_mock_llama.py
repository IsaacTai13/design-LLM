"""The mock llama-server holds, releases, fails and notices disconnects on command."""
import threading

import httpx
import pytest

pytest_plugins = ["tests.fixtures_plugin"]

PAYLOAD = {"messages": [{"role": "user", "content": "hi"}], "max_tokens": 16, "stream": True}


def _post_in_threads(url, n):
    results = [None] * n

    def worker(i):
        with httpx.Client(timeout=30) as c:
            results[i] = c.post(url, json=PAYLOAD).status_code

    threads = [threading.Thread(target=worker, args=(i,), daemon=True) for i in range(n)]
    for t in threads:
        t.start()
    return threads, results


def test_accepts_eight_concurrent(mock_llama):
    ctl = mock_llama.control
    threads, results = _post_in_threads(mock_llama.base_url + "/v1/chat/completions", 8)
    assert ctl.wait_until(lambda: ctl.in_flight == 8)
    assert ctl.completed == 0
    ctl.release(8)
    assert ctl.wait_until(lambda: ctl.completed == 8)
    for t in threads:
        t.join(timeout=10)
    assert results == [200] * 8


def test_auto_reply_reports_usage(mock_llama):
    ctl = mock_llama.control
    ctl.mode = "auto"
    ctl.tokens_per_reply = 5
    r = httpx.post(mock_llama.base_url + "/v1/chat/completions", json=PAYLOAD)
    assert r.headers["content-type"].startswith("text/event-stream")
    chunks = [line for line in r.text.splitlines() if line.startswith("data: {")]
    assert '"completion_tokens": 5' in chunks[-1]
    assert len(chunks) == 6


def test_fail_status(mock_llama):
    ctl = mock_llama.control
    ctl.mode = "auto"
    ctl.fail_status = 500
    assert httpx.post(mock_llama.base_url + "/v1/chat/completions", json=PAYLOAD).status_code == 500


def test_disconnect_while_held_is_counted(mock_llama):
    ctl = mock_llama.control
    ctl.tokens_per_reply = 4
    ctl.hold_after_tokens = 1
    with httpx.Client(timeout=30) as c:
        with c.stream("POST", mock_llama.base_url + "/v1/chat/completions", json=PAYLOAD) as r:
            for line in r.iter_lines():
                if line.startswith("data: {"):
                    break
    assert ctl.wait_until(lambda: ctl.upstream_disconnects == 1)
    assert ctl.wait_until(lambda: ctl.in_flight == 0)
    assert ctl.completed == 0


def test_side_endpoints(mock_llama):
    base = mock_llama.base_url
    assert httpx.get(base + "/health").status_code == 200
    assert "llamacpp:" in httpx.get(base + "/metrics").text
    assert httpx.post(base + "/tokenize", json={"content": "a b"}).json()["tokens"]
    assert mock_llama.control.tokenize_calls == 1
    assert any(s["headers"] for s in mock_llama.control.requests_seen)


def test_break_next_resets_mid_answer(mock_llama):
    ctl = mock_llama.control
    ctl.mode = "auto"
    ctl.hold_after_tokens = 1
    ctl.break_next = True
    with pytest.raises(httpx.HTTPError):
        with httpx.Client(timeout=30) as c:
            with c.stream("POST", mock_llama.base_url + "/v1/chat/completions", json=PAYLOAD) as r:
                for _ in r.iter_lines():
                    pass
    assert ctl.wait_until(lambda: ctl.upstream_disconnects == 1 and ctl.in_flight == 0)
    assert ctl.break_next is False  # one break only
    assert httpx.post(mock_llama.base_url + "/v1/chat/completions", json=PAYLOAD).status_code == 200
