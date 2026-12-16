"""Shared fixtures: mock_llama, api_keys, gateway, client.

Later features keep this contract: tests ask for these fixtures by name and
never start servers or write key files themselves. They live in this plugin
module (not only in conftest.py) so they still load when pytest runs with
``--noconftest``: every test module that uses them sets
``pytest_plugins = ["tests.fixtures_plugin"]``, and conftest.py loads the same
plugin for any other test under tests/.
"""
import json

import httpx
import pytest

from tests.gateway_server import GatewayServer, load_gateway_module
from tests.mock_llama import start_mock_llama

TEST_KEYS = {
    "key-alice": {"user": "alice", "revoked": False},
    "key-bob": {"user": "bob", "revoked": False},
}


@pytest.fixture
def mock_llama():
    """A running mock llama-server; ``mock_llama.control`` is its MockControl."""
    handle = start_mock_llama()
    yield handle
    handle.stop()


@pytest.fixture
def api_keys(tmp_path, monkeypatch):
    """A temporary ApiKeyFile with key-alice and key-bob; API_KEYS_FILE points to it."""
    path = tmp_path / "api_keys.json"
    path.write_text(json.dumps(TEST_KEYS, indent=2), encoding="utf-8")
    monkeypatch.setenv("API_KEYS_FILE", str(path))
    return path


@pytest.fixture
def gateway(mock_llama, api_keys, monkeypatch):
    """The gateway served by uvicorn on a free port, talking to the mock."""
    monkeypatch.setenv("INFERENCE_URL", mock_llama.base_url)
    monkeypatch.setenv("EMIT_METRICS", "false")
    monkeypatch.setenv("EXPOSE_DEBUG", "true")
    monkeypatch.setenv("SAFETY_MODE", "off")
    server = GatewayServer(load_gateway_module())
    yield server
    mock_llama.control.release(10_000)
    server.stop()


@pytest.fixture
def client(gateway):
    """httpx client bound to the gateway, sending X-API-Key: key-alice by default."""
    with httpx.Client(base_url=gateway.base_url, headers={"X-API-Key": "key-alice"}, timeout=30) as c:
        yield c
