#!/usr/bin/env python3
"""Show the compose wiring without Docker, as text evidence.

Usage:
  python3 docs/skills/verify-llm-architect/scripts/compose_check.py <run>

Writes <run>/compose_check.txt and prints the same text:
  1. services, environment, volumes and ports of every service in the root docker-compose.yml;
  2. the MODIFIED_FILES reasons for docker-compose.yml and services/gateway/main.py
     (the teacher files this project changed);
  3. the gateway started with API_KEYS_FILE pointing at <run>/missing/api_keys.json (does not
     exist): its exit code and last output line (the startup error);
  4. the gateway started with API_KEYS_FILE pointing at a copy of api_keys.example.json
     (<run>/compose_keys/api_keys.json): its exit code and how many keys it loaded
     (api_keys_loaded, the same number /debug/config shows) next to the number of
     non-revoked keys in the example.
Never prints a key value. Needs the packages in requirements-dev.txt.
"""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import yaml


def repo_root():
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / ".git").exists():
            return parent
    raise SystemExit("no .git found above " + str(here))


ROOT = repo_root()
sys.path.insert(0, str(ROOT))
DEBUG_COUNT = ("from fastapi.testclient import TestClient; import main; "
               "print(TestClient(main.app).get('/debug/config').json()['api_keys_loaded'])")


def gateway_run(key_path, code):
    env = {k: v for k, v in os.environ.items() if k != "API_KEYS_JSON"}
    env.update({"API_KEYS_FILE": str(key_path), "EMIT_METRICS": "false", "EXPOSE_DEBUG": "true",
                "INFERENCE_URL": "http://127.0.0.1:9", "PYTHONDONTWRITEBYTECODE": "1"})
    return subprocess.run([sys.executable, "-c", code], cwd=str(ROOT / "services" / "gateway"),
                          env=env, capture_output=True, text=True, timeout=120)


def main():
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    run = Path(sys.argv[1]).resolve()
    run.mkdir(parents=True, exist_ok=True)
    lines = []
    compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    services = compose["services"]
    lines.append("services: " + ", ".join(sorted(services)))
    for name in sorted(services):
        svc = services[name]
        shown = {k: svc.get(k) for k in ("build", "image", "ports", "environment", "volumes")}
        lines.append(name + ": " + json.dumps(shown, ensure_ascii=False))
    lines.append("top-level volumes: " + ", ".join(sorted(compose.get("volumes") or {})))

    from tests.test_skeleton import MODIFIED_FILES
    for path in ("docker-compose.yml", "services/gateway/main.py"):
        lines.append("MODIFIED_FILES[%s]: %s" % (path, MODIFIED_FILES[path]))

    missing = run / "missing" / "api_keys.json"
    r = gateway_run(missing, "import main")
    out = (r.stdout + r.stderr).strip().splitlines()
    lines.append("missing key file: exit code %d; %s" % (r.returncode, out[-1] if out else ""))

    example = ROOT / "api_keys.example.json"
    copy = run / "compose_keys" / "api_keys.json"
    copy.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(example, copy)
    active = sum(1 for v in json.loads(example.read_text(encoding="utf-8")).values() if not v["revoked"])
    r = gateway_run(copy, DEBUG_COUNT)
    loaded = r.stdout.strip().splitlines()[-1] if r.stdout.strip() else "?"
    lines.append("example key file: exit code %d; api_keys_loaded=%s; non-revoked in example=%d"
                 % (r.returncode, loaded, active))
    text = "\n".join(lines) + "\n"
    (run / "compose_check.txt").write_text(text, encoding="utf-8")
    print(text, end="")


if __name__ == "__main__":
    main()
