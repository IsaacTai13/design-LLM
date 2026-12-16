"""F5: /debug/config shows the capacity settings and live busy/queued, never a raw key."""
import dataclasses
import json
import threading
import time
from pathlib import Path

import httpx

pytest_plugins = ["tests.fixtures_plugin"]

ROOT = Path(__file__).resolve().parent.parent
HELLO = [{"role": "user", "content": "hello"}]


def _until(predicate, timeout=10.0):
    pause = threading.Event()
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() > deadline:
            return False
        pause.wait(0.02)
    return True


def test_settings_and_live_counts(mock_llama, gateway):
    m = gateway.module
    ctl = mock_llama.control
    settings = dataclasses.replace(m.load_settings(), gateway_slots=3, max_queue=2, queue_wait_ms=700,
                                   quota_tokens_per_min=12345)
    state = m.build_state(settings)
    m.app.state.gw = state
    url = gateway.base_url + "/debug/config"
    cfg = httpx.get(url).json()
    assert (cfg["gateway_slots"], cfg["max_queue"], cfg["queue_wait_ms"]) == (3, 2, 700)
    assert cfg["quota_tokens_per_min"] == 12345 and cfg["token_counter"] == "estimate"
    assert (cfg["busy"], cfg["queued"]) == (0, 0)

    ctl.mode = "hold"
    results = []
    body = {"messages": HELLO, "max_tokens": 16}
    t = threading.Thread(target=lambda: results.append(
        httpx.post(gateway.base_url + "/v1/chat", json=body, headers={"X-API-Key": "key-alice"}, timeout=30)),
        daemon=True)
    t.start()
    try:
        assert ctl.wait_until(lambda: ctl.in_flight == 1)
        assert _until(lambda: state.admission.snapshot().busy == 1)
        assert httpx.get(url).json()["busy"] == 1
    finally:
        ctl.release(1)
        t.join(timeout=30)
    assert results[0].status_code == 200
    assert _until(lambda: state.admission.snapshot().busy == 0)
    assert httpx.get(url).json()["busy"] == 0


def test_no_raw_key_in_text(gateway):
    m = gateway.module
    example = ROOT / "api_keys.example.json"
    m.app.state.gw = m.build_state(dataclasses.replace(m.load_settings(), api_keys_file=str(example)))
    text = httpx.get(gateway.base_url + "/debug/config").text
    raw_keys = json.loads(example.read_text(encoding="utf-8"))
    assert raw_keys and [k for k in raw_keys if k in text] == []
