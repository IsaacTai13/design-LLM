"""The project skeleton: teacher's W12 files copied unchanged (except MODIFIED_FILES)."""
import hashlib
import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parent.parent
MANIFEST = ROOT / "tests" / "fixtures" / "w12_manifest.json"
BRIEF = ROOT / "_brief" / "W12" / "capstone-llm-serving"
CONTEXT_FILE = "cdk/cdk.context.json"

# Every edit to a copied teacher file is listed here with a one-line reason.
MODIFIED_FILES = {
    "cdk/cdk.json": "model_bucket replaced by REPLACE_ME so the teacher's S3 bucket name is not reused.",
    "docker-compose.yml": "F8: added Person A's conversation service and its db (paths from the root); gateway and conversation read one read-only key file via API_KEYS_FILE.",
    "load-test/load-test.yml": "F6: second payload keys.csv (skipHeader) and an X-API-Key: {{ api_key }} header on every request; phases unchanged.",
    "load-test/load-test-containment.yml": "F6: second payload keys.csv (skipHeader) and an X-API-Key: {{ api_key }} header on every request; phases unchanged.",
    "scripts/measure_throughput.py": "F6: sends MEASURE_API_KEY as the X-API-Key header on every request; exits 2 without sending when it is unset.",
    "README.md": "Appended a link to the operate-and-verify skill (docs/skills/verify-llm-architect).",
    "services/gateway/main.py": "F2: X-API-Key check, max_tokens and input-token limits; F3: per-key token quota (QuotaLedger, 429 rate_limited); F4: bounded slots and queue (Admission, 503 overloaded); F8: startup fails with a KeyFileError naming the path and api_keys.example.json when API_KEYS_FILE is missing or a directory; F9: upstream failures classified once (UPSTREAM_RENDER): 504 timeout before the first token, every other upstream failure 502 upstream, 503 only overloaded; F10: reads the key table from API_KEYS_JSON (wins over API_KEYS_FILE); F11: OPEN_LOADTEST serves a request without an X-API-Key as open-loadtest.",
    "cdk/stack.py": "F10: only appended at the end of the file: key secret injected as API_KEYS_JSON, capacity and open-loadtest environment variables, the conversation service and a minimum-size Postgres.",
}

EXPECTED_KEYS = sorted([
    "README.md", "docker-compose.yml", "models/README.txt",
    "cdk/app.py", CONTEXT_FILE, "cdk/cdk.json", "cdk/requirements.txt", "cdk/stack.py",
    "load-test/load-test.yml", "load-test/load-test-containment.yml", "load-test/prompts.csv",
    "scripts/break_scenarios.py", "scripts/measure_throughput.py", "scripts/requirements.txt", "scripts/seed.py",
    "services/gateway/Dockerfile", "services/gateway/main.py", "services/gateway/requirements.txt",
    "services/inference/Dockerfile", "services/inference/entrypoint.sh",
    "services/model_fetcher/Dockerfile", "services/model_fetcher/fetch.py", "services/model_fetcher/requirements.txt",
])


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def manifest():
    return json.loads(MANIFEST.read_text(encoding="utf-8"))


def copied():
    return [k for k in manifest() if k != CONTEXT_FILE]


def has_git():
    return shutil.which("git") is not None and (ROOT / ".git").exists()


def test_layout():
    assert len(copied()) == 22
    assert [f for f in copied() if not (ROOT / f).is_file()] == []
    # `cdk deploy` writes this cache file next to the app, so it may exist on a machine that
    # deployed; what must hold is that the repo does not ship it (it is git-ignored).
    if has_git():
        tracked = subprocess.run(["git", "ls-files", CONTEXT_FILE], cwd=ROOT, capture_output=True, text=True, check=True)
        assert tracked.stdout.strip() == ""
    else:
        assert not os.path.lexists(ROOT / CONTEXT_FILE)
    assert not os.path.lexists(ROOT / "design-LLM")


def test_gitignore_entries():
    lines = {line.strip() for line in (ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()}
    for entry in ["_brief/", "models/*.gguf", "api_keys.json", "load-test/keys.csv", ".venv/"]:
        assert entry in lines


def test_brief_not_tracked():
    if not has_git():
        pytest.skip("git not available")
    out = subprocess.run(["git", "ls-files", "_brief"], cwd=ROOT, capture_output=True, text=True, check=True)
    assert out.stdout.strip() == ""
    for probe in ["_brief/x", "api_keys.json", "models/x.gguf", "load-test/keys.csv", ".venv/x"]:
        r = subprocess.run(["git", "check-ignore", "-q", "--no-index", probe], cwd=ROOT)
        assert r.returncode == 0, probe


def test_manifest_complete():
    data = manifest()
    assert sorted(data) == EXPECTED_KEYS
    for value in data.values():
        assert len(value) == 64 and all(c in "0123456789abcdef" for c in value)


def test_manifest_matches_source():
    if not BRIEF.is_dir():
        pytest.skip("teacher folder _brief/W12/capstone-llm-serving not present")
    listing = sorted(p.relative_to(BRIEF).as_posix() for p in BRIEF.rglob("*") if p.is_file())
    assert listing == sorted(manifest())
    assert {k: sha(BRIEF / k) for k in listing} == manifest()


def test_copied_files_match():
    data = manifest()
    assert set(MODIFIED_FILES) <= set(copied())
    assert all(reason.strip() for reason in MODIFIED_FILES.values())
    for f in copied():
        if f in MODIFIED_FILES:
            assert sha(ROOT / f) != data[f], "%s is listed as modified but unchanged" % f
        else:
            assert sha(ROOT / f) == data[f], "%s differs from the teacher's file" % f


def _project_files():
    if has_git():
        out = subprocess.run(["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
                             cwd=ROOT, capture_output=True, check=True)
        return [p for p in out.stdout.decode().split("\0") if p]
    skip = {".git", ".venv", "_brief", "node_modules"}
    found = []
    for base, dirs, names in os.walk(ROOT):
        dirs[:] = [d for d in dirs if d not in skip]
        found += [Path(base, n).relative_to(ROOT).as_posix() for n in names]
    return found


def test_no_brief_copies():
    teacher = set(manifest().values())
    offenders = [f for f in _project_files()
                 if f not in manifest() and (ROOT / f).is_file() and sha(ROOT / f) in teacher]
    assert offenders == []


def test_model_bucket_placeholder():
    text = (ROOT / "cdk/cdk.json").read_text(encoding="utf-8")
    data = json.loads(text)
    assert data["context"]["model_bucket"] == "REPLACE_ME"
    assert data["context"]["model_key"] == "models/Qwen3.5-2B-Q4_K_M.gguf"
    assert data["app"] == "python3 app.py"
    assert "dinokonstantopoulos" not in text


def test_compose_matches_original():
    services = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))["services"]
    assert set(services) == {"gateway", "inference", "conversation", "db"}
    assert services["inference"] == {
        "profiles": ["full"],
        "build": "./services/inference",
        "ports": ["8080:8080"],
        "environment": {"MODEL_PATH": "/models/model.gguf", "LLAMA_PARALLEL": "2",
                        "LLAMA_CTX": "4096", "LLAMA_THREADS": "4"},
        "volumes": ["./models:/models:ro"],
    }
    assert services["gateway"]["build"] == "./services/gateway"
    assert services["gateway"]["ports"] == ["8000:8000"]


def test_conversation_placeholder():
    text = (ROOT / "services/conversation/README.md").read_text(encoding="utf-8")
    for needle in ["Person A", "健康檢查", "環境變數", "啟動"]:
        assert needle in text
    conversation = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))["services"]["conversation"]
    assert conversation["build"] == "./services/conversation"
    assert conversation["ports"] == ["8001:8001"]


def test_verify_skill_links():
    target = ROOT / "docs/skills/verify-llm-architect"
    assert target.is_dir() and not target.is_symlink()
    text = (target / "SKILL.md").read_text(encoding="utf-8")
    for needle in ["X-API-Key", "curl", "/v1/chat", "pytest", "mock"]:
        assert needle in text
    links = [ROOT / "docs/skills/verify-design-llm"]
    claude_link = ROOT / ".claude/skills/verify-llm-architect"
    if os.path.lexists(claude_link):
        links.append(claude_link)
    for link in links:
        assert link.is_symlink() and link.resolve() == target.resolve()
