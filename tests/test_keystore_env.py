"""F10: API_KEYS_JSON gives the gateway its key table from an environment variable (Secrets Manager on AWS)."""
import dataclasses
import json

import httpx
import pytest

pytest_plugins = ["tests.fixtures_plugin"]

HELLO = [{"role": "user", "content": "hello"}]
JSON_KEYS = {"key-json-1": {"user": "j1", "revoked": False}, "key-json-2": {"user": "j2", "revoked": False},
             "key-json-gone": {"user": "gone", "revoked": True}}


def _rebuild(gateway):
    m = gateway.module
    m.app.state.gw = m.build_state(m.load_settings())


def _post(gateway, key):
    with httpx.Client(base_url=gateway.base_url, timeout=30) as c:
        return c.post("/v1/chat", json={"messages": HELLO, "max_tokens": 16}, headers={"X-API-Key": key})


def test_json_wins_over_the_file_and_counts_its_keys(mock_llama, gateway, monkeypatch):
    mock_llama.control.mode = "auto"
    monkeypatch.setenv("API_KEYS_JSON", json.dumps(JSON_KEYS))
    _rebuild(gateway)
    with httpx.Client(base_url=gateway.base_url, timeout=30) as c:
        assert c.get("/debug/config").json()["api_keys_loaded"] == 2  # the revoked one is left out
    assert _post(gateway, "key-json-1").status_code == 200
    assert _post(gateway, "key-alice").status_code == 401  # only in the file
    assert _post(gateway, "key-json-gone").status_code == 401


def test_bad_json_stops_the_start_and_names_the_variable(gateway, monkeypatch):
    monkeypatch.setenv("API_KEYS_JSON", "{not json")
    m = gateway.module
    with pytest.raises(ValueError, match="API_KEYS_JSON"):
        m.build_state(m.load_settings())


def test_json_must_be_an_object(gateway, monkeypatch):
    monkeypatch.setenv("API_KEYS_JSON", "[1, 2]")
    m = gateway.module
    with pytest.raises(ValueError, match="API_KEYS_JSON"):
        m.build_state(m.load_settings())


def test_without_the_variable_the_file_is_used(gateway, mock_llama):
    mock_llama.control.mode = "auto"
    assert _post(gateway, "key-alice").status_code == 200


def test_the_priority_is_written_down():
    from pathlib import Path
    root = Path(__file__).resolve().parent.parent
    assert "API_KEYS_JSON" in (root / "services/gateway/main.py").read_text(encoding="utf-8")
    assert "API_KEYS_JSON" in (root / "docs/Shared-Specification.md").read_text(encoding="utf-8")
