"""Load-test keys: make_artillery_keys.py, the Artillery payload, and the example keys' quota."""
import csv
import json
import math
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import yaml

from tests.gateway_server import GatewayServer, load_gateway_module
from tests.mock_llama import start_mock_llama

ROOT = Path(__file__).resolve().parent.parent
SCRIPT = ROOT / "scripts" / "make_artillery_keys.py"
EXAMPLE = ROOT / "api_keys.example.json"
YAMLS = {"load-test.yml": (60, 17), "load-test-containment.yml": (240, 12)}
SCRUB = ("LOAD_TEST_API_KEYS", "API_KEYS_FILE", "QUOTA_TOKENS_PER_MIN", "GATEWAY_SLOTS", "MAX_QUEUE",
         "QUEUE_WAIT_MS", "TOKEN_COUNTER", "INFERENCE_URL", "INFERENCE_READ_TIMEOUT_S")


def _run(args, **env):
    child = {k: v for k, v in os.environ.items() if k not in SCRUB}
    child.update(env)
    return subprocess.run([sys.executable, str(SCRIPT)] + args, cwd=str(ROOT), env=child,
                          capture_output=True, text=True, timeout=60)


def _rows(path):
    with open(str(path), encoding="utf-8", newline="") as fh:
        return [row[0] for row in csv.reader(fh) if row]


def _keyfile(tmp_path, n_load, extra=None):
    data = {"k-%d" % i: {"user": "loadtest-%d" % i, "revoked": False, "tokens_per_minute": 60000}
            for i in range(n_load)}
    data["k-old"] = {"user": "loadtest-x", "revoked": True}
    data["k-alice"] = {"user": "alice", "revoked": False}
    data.update(extra or {})
    path = tmp_path / "keys.json"
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_env_keys_in_order_and_win_over_file(tmp_path):
    out = tmp_path / "keys.csv"
    r = _run(["--keys-file", str(_keyfile(tmp_path, 5)), "--out", str(out)], LOAD_TEST_API_KEYS=" zk-b, zk-a ,zk-c")
    assert r.returncode == 0, r.stderr
    assert _rows(out) == ["api_key", "zk-b", "zk-a", "zk-c"]
    assert "zk-" not in r.stdout + r.stderr


def test_keys_file_takes_first_four_loadtest_users(tmp_path):
    out = tmp_path / "keys.csv"
    r = _run(["--keys-file", str(_keyfile(tmp_path, 6)), "--out", str(out)])
    assert r.returncode == 0, r.stderr
    assert _rows(out) == ["api_key", "k-0", "k-1", "k-2", "k-3"]


def test_too_few_keys_exit_2_and_no_file(tmp_path):
    out = tmp_path / "keys.csv"
    r = _run(["--keys-file", str(_keyfile(tmp_path, 3)), "--out", str(out)])
    assert r.returncode == 2
    assert "loadtest" in r.stderr and "Traceback" not in r.stderr
    assert not out.exists()
    assert [p.name for p in tmp_path.iterdir() if p.suffix == ".csv"] == []


def test_no_source_exit_2(tmp_path):
    r = _run(["--out", str(tmp_path / "keys.csv")])
    assert r.returncode == 2 and "LOAD_TEST_API_KEYS" in r.stderr


def test_yaml_payload_and_header():
    for name, phases in YAMLS.items():
        text = (ROOT / "load-test" / name).read_text(encoding="utf-8")
        cfg = yaml.safe_load(text)
        payload = cfg["config"]["payload"]
        assert [p["path"] for p in payload] == ["prompts.csv", "keys.csv"]
        assert payload[1]["fields"] == ["api_key"] and payload[1]["skipHeader"] is True
        assert [(p["duration"], p["arrivalCount"]) for p in cfg["config"]["phases"]] == [phases]
        for step in cfg["scenarios"][0]["flow"]:
            assert step["post"]["headers"] == {"X-API-Key": "{{ api_key }}"}
        assert "replace-me" not in text


def _settings():
    module = load_gateway_module("gateway_main_load_keys_settings")
    return module.Settings()


def _busiest_minute():
    cfg = yaml.safe_load((ROOT / "load-test" / "load-test.yml").read_text(encoding="utf-8"))
    return max(math.ceil(p["arrivalCount"] * min(60, p["duration"]) / p["duration"]) for p in cfg["config"]["phases"])


def test_example_loadtest_keys_cover_bound():
    s = _settings()
    bound = _busiest_minute() * (s.max_input_tokens + s.max_tokens_limit)
    data = json.loads(EXAMPLE.read_text(encoding="utf-8"))
    load = [e for e in data.values() if e["user"].startswith("loadtest") and e["revoked"] is False]
    assert len(load) >= 4
    assert all(e["tokens_per_minute"] >= bound for e in load), bound


def _burst(url, keys, count, max_tokens):
    def one(i):
        body = {"messages": [{"role": "user", "content": "hello"}], "max_tokens": max_tokens, "stream": False}
        r = httpx.post(url + "/v1/chat", json=body, headers={"X-API-Key": keys[i % len(keys)]}, timeout=60)
        return i % len(keys), r.status_code
    with ThreadPoolExecutor(max_workers=8) as pool:
        return list(pool.map(one, range(count)))


def test_example_keys_never_401_or_429_under_load(tmp_path, monkeypatch):
    out = tmp_path / "keys.csv"
    assert _run(["--keys-file", str(EXAMPLE), "--out", str(out)]).returncode == 0
    keys = _rows(out)[1:]
    mock = start_mock_llama()
    server = None
    try:
        for name in SCRUB:
            monkeypatch.delenv(name, raising=False)
        monkeypatch.setenv("API_KEYS_FILE", str(EXAMPLE))
        monkeypatch.setenv("INFERENCE_URL", mock.base_url)
        monkeypatch.setenv("EMIT_METRICS", "false")
        monkeypatch.setenv("SAFETY_MODE", "off")
        server = GatewayServer(load_gateway_module("gateway_main_load_keys"))
        mock.control.mode = "auto"
        results = []
        for count, max_tokens in ((_busiest_minute(), 200), (60, 256)):
            mock.control.tokens_per_reply = max_tokens
            results.append(_burst(server.base_url, keys, count, max_tokens))
    finally:
        mock.control.release(10000)
        if server is not None:
            server.stop()
        mock.stop()
    for batch in results:
        assert {c for _, c in batch} <= {200, 503}, batch
        assert {k for k, c in batch if c == 200} == set(range(len(keys)))
