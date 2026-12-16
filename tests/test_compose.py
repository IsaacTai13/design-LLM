"""F8: the root docker-compose.yml runs gateway, conversation and db with one shared key file.

Person A's code under services/conversation/ is never imported here: the key
loader is run in a subprocess.
"""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import httpx
import pytest
import yaml

from tests.gateway_server import GatewayServer, load_gateway_module

pytest_plugins = ["tests.fixtures_plugin"]

ROOT = Path(__file__).resolve().parent.parent
COMPOSE = ROOT / "docker-compose.yml"
EXAMPLE = ROOT / "api_keys.example.json"
GATEWAY_DIR = ROOT / "services" / "gateway"
CONVERSATION_DIR = ROOT / "services" / "conversation"
KEY_PATH = "/run/keys/api_keys.json"


def _services():
    return yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))["services"]


def _example():
    return json.loads(EXAMPLE.read_text(encoding="utf-8"))


def _child_env(extra):
    env = {k: v for k, v in os.environ.items() if k != "API_KEYS_JSON"}
    env.update(extra)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def test_compose_services_and_inference_original():
    services = _services()
    assert set(services) == {"gateway", "inference", "conversation", "db"}
    assert services["inference"] == {
        "profiles": ["full"],
        "build": "./services/inference",
        "ports": ["8080:8080"],
        "environment": {"MODEL_PATH": "/models/model.gguf", "LLAMA_PARALLEL": "2",
                        "LLAMA_CTX": "4096", "LLAMA_THREADS": "4"},
        "volumes": ["./models:/models:ro"],
    }
    assert (ROOT / "services" / "conversation" / "README.md").is_file()


def test_gateway_stays_one_replica_without_inline_keys():
    gateway = _services()["gateway"]
    assert gateway["build"] == "./services/gateway" and gateway["ports"] == ["8000:8000"]
    assert not {"deploy", "replicas", "scale"} & set(gateway)
    assert "--workers" not in json.dumps(gateway.get("command") or "")
    assert "GATEWAY_API_KEY" not in COMPOSE.read_text(encoding="utf-8")


def _assert_shared_key_mount(svc):
    assert svc["environment"]["API_KEYS_FILE"] == KEY_PATH
    mounts = [v for v in svc["volumes"] if isinstance(v, dict)]
    assert {"type": "bind", "source": "./api_keys.json", "target": KEY_PATH,
            "read_only": True, "bind": {"create_host_path": False}} in mounts
    assert [v for v in svc["volumes"] if isinstance(v, str) and "api_keys.json" in v] == []


def test_api_keys_file_both_services():
    services = _services()
    for name in ("gateway", "conversation"):
        _assert_shared_key_mount(services[name])


def test_conversation_env():
    env = _services()["conversation"]["environment"]
    assert "API_KEYS_JSON" not in env and "GATEWAY_API_KEY" not in env
    assert env["GATEWAY_URL"] == "http://gateway:8000"
    assert "@db:" in env["DATABASE_URL"]


def test_db_paths_from_root():
    vols = _services()["db"]["volumes"]
    assert "./services/conversation/docker/initdb:/docker-entrypoint-initdb.d:ro" in vols
    assert any(v.split(":")[0] == "conversation-data" for v in vols)
    assert "conversation-data" in yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))["volumes"]
    assert (CONVERSATION_DIR / "docker" / "initdb").is_dir()


def test_example_keys_are_fake():
    for raw, entry in _example().items():
        assert "replace-me" in raw
        assert isinstance(entry["user"], str) and isinstance(entry["revoked"], bool)


def test_conversation_loads_key_file(tmp_path):
    key_file = tmp_path / "api_keys.json"
    shutil.copyfile(EXAMPLE, key_file)
    env = {str(k): str(v) for k, v in _services()["conversation"]["environment"].items()}
    env["API_KEYS_FILE"] = str(key_file)
    code = "from app.auth import load_key_table; print(len(load_key_table()))"
    r = subprocess.run([sys.executable, "-c", code], cwd=str(CONVERSATION_DIR), env=_child_env(env),
                       capture_output=True, text=True, timeout=120)
    if "ModuleNotFoundError" in r.stderr:
        missing = r.stderr.strip().splitlines()[-1]
        pytest.fail("conversation key loader is missing a package: " + missing)
    assert r.returncode == 0, r.stderr[-2000:]
    print("load_key_table() entries:", r.stdout.strip().splitlines()[-1])
    active = [k for k, v in _example().items() if not v["revoked"]]
    assert r.stdout.strip().splitlines()[-1] == str(len(active))


def _import_gateway(key_path):
    env = _child_env({"API_KEYS_FILE": str(key_path), "EMIT_METRICS": "false",
                      "INFERENCE_URL": "http://127.0.0.1:9"})
    return subprocess.run([sys.executable, "-c", "import main"], cwd=str(GATEWAY_DIR), env=env,
                          capture_output=True, text=True, timeout=120)


def test_missing_key_file_message(tmp_path):
    folder = tmp_path / "trap" / "api_keys.json"
    folder.mkdir(parents=True)
    for path in (tmp_path / "nowhere" / "api_keys.json", folder):
        r = _import_gateway(path)
        out = r.stdout + r.stderr
        assert r.returncode != 0
        assert str(path) in out and "api_keys.example.json" in out
        assert [k for k in _example() if k in out] == []
        print(out.strip().splitlines()[-1])
    good = tmp_path / "api_keys.json"
    shutil.copyfile(EXAMPLE, good)
    r = _import_gateway(good)
    assert r.returncode == 0, (r.stdout + r.stderr)[-2000:]


def test_compose_smoke_with_mock(tmp_path, mock_llama, monkeypatch):
    """The gateway started with compose's own environment, key file = example copy, mock upstream."""
    key_file = tmp_path / "api_keys.json"
    shutil.copyfile(EXAMPLE, key_file)
    env = _services()["gateway"]["environment"]
    assert env["API_KEYS_FILE"] == KEY_PATH
    for name, value in env.items():
        monkeypatch.setenv(str(name), str(value))
    monkeypatch.setenv("API_KEYS_FILE", str(key_file))
    monkeypatch.setenv("INFERENCE_URL", mock_llama.base_url)
    mock_llama.control.mode = "auto"
    keys = _example()
    active = next(k for k, v in keys.items() if not v["revoked"])
    revoked = next(k for k, v in keys.items() if v["revoked"])
    server = GatewayServer(load_gateway_module("gateway_compose_smoke"))
    body = {"messages": [{"role": "user", "content": "hi"}], "max_tokens": 8}
    try:
        with httpx.Client(base_url=server.base_url, timeout=30) as c:
            assert c.post("/v1/chat", json=body, headers={"X-API-Key": active}).status_code == 200
            r = c.post("/v1/chat", json=body)
            assert (r.status_code, r.json()) == (401, {"error": "invalid_api_key"})
            r = c.post("/v1/chat", json=body, headers={"X-API-Key": revoked})
            assert (r.status_code, r.json()) == (401, {"error": "invalid_api_key"})
    finally:
        mock_llama.control.release(10_000)
        server.stop()


def _git(*args):
    return subprocess.run(["git", *args], cwd=str(ROOT), capture_output=True, text=True, timeout=60)


def test_conversation_untouched():
    """Person A's folder is the same as where this branch left origin/main: nothing changed or added."""
    if shutil.which("git") is None or not (ROOT / ".git").exists():
        pytest.skip("not a git checkout")
    base = _git("merge-base", "HEAD", "origin/main")
    if base.returncode != 0:
        pytest.skip("origin/main not fetched: " + base.stderr.strip())
    changed = _git("diff", "--name-only", base.stdout.strip(), "--", "services/conversation")
    added = _git("ls-files", "--others", "--exclude-standard", "--", "services/conversation")
    assert changed.returncode == 0 and added.returncode == 0, changed.stderr + added.stderr
    assert changed.stdout.split() == [] and added.stdout.split() == []
