#!/usr/bin/env python3
"""One-shot check: start mock + gateway, send a JSON and an SSE chat, save evidence, stop.

Usage:
  python3 docs/skills/verify-llm-architect/scripts/smoke.py <run>

Writes <run>/smoke.txt with each request and its response; exit code 0 when
the gateway answered 200 with the Shared-Specification JSON fields and an SSE
stream ending in type=done, 401 invalid_api_key without a valid key, 400
context_overflow for max_tokens 0, 257 and 1000, 200 for max_tokens 1 and 256,
and a body user_id="bob" logged as the key's own user in request_complete. It copies api_keys.example.json to
<run>/api_keys.json (API_KEYS_FILE) and sends one of its placeholder keys.
"""
import contextlib
import hashlib
import io
import json
import os
import sys
from pathlib import Path


def repo_root():
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / ".git").exists():
            return parent
    raise SystemExit("cannot find the repository root (.git)")


def main():
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    root = repo_root()
    sys.path.insert(0, str(root))
    run = Path(sys.argv[1]).resolve()
    run.mkdir(parents=True, exist_ok=True)

    import httpx
    from tests.gateway_server import GatewayServer, load_gateway_module
    from tests.mock_llama import start_mock_llama

    mock = start_mock_llama()
    mock.control.mode = "auto"
    keys_file = run / "api_keys.json"
    keys_file.write_text((root / "api_keys.example.json").read_text(encoding="utf-8"), encoding="utf-8")
    table = json.loads(keys_file.read_text(encoding="utf-8"))
    good_key = next(k for k, v in table.items() if not v["revoked"])
    os.environ.update({"INFERENCE_URL": mock.base_url, "EMIT_METRICS": "false", "EXPOSE_DEBUG": "true",
                       "API_KEYS_FILE": str(keys_file)})
    gw = GatewayServer(load_gateway_module())
    gw_file = root / "services" / "gateway" / "main.py"
    digest = hashlib.sha256(gw_file.read_bytes()).hexdigest()[:12]
    out = ["gateway under test: %s sha256 %s" % (gw_file, digest)]
    ok = True
    try:
        with httpx.Client(base_url=gw.base_url, headers={"X-API-Key": good_key}, timeout=30) as c:
            body = {"messages": [{"role": "user", "content": "hello"}], "max_tokens": 16}
            r = c.post("/v1/chat", json=body)
            out.append("POST /v1/chat %s\n-> %s %s" % (json.dumps(body), r.status_code, r.text))
            fields = ["text", "blocked", "output_tokens", "thinking_tokens", "ttft_ms", "total_ms", "tokens_per_second"]
            ok &= r.status_code == 200 and all(f in r.json() for f in fields)
            body["stream"] = True
            r = c.post("/v1/chat", json=body)
            out.append("POST /v1/chat %s\n-> %s %s" % (json.dumps(body), r.status_code, r.text))
            ok &= r.status_code == 200 and '"type": "done"' in r.text.strip().splitlines()[-1]
            r = c.post("/v1/chat", json=body, headers={"X-API-Key": ""})
            out.append("POST /v1/chat without a valid X-API-Key\n-> %s %s" % (r.status_code, r.text))
            ok &= r.status_code == 401 and r.json() == {"error": "invalid_api_key"}
            big = {"messages": body["messages"], "max_tokens": 1000}
            r = c.post("/v1/chat", json=big)
            out.append("POST /v1/chat %s\n-> %s %s" % (json.dumps(big), r.status_code, r.text))
            ok &= r.status_code == 400 and r.json() == {"error": "context_overflow"}
            for mt, want in ((0, 400), (257, 400), (1, 200), (256, 200)):
                r = c.post("/v1/chat", json={"messages": body["messages"], "max_tokens": mt})
                out.append("POST /v1/chat max_tokens=%s\n-> %s %s" % (mt, r.status_code, r.text))
                ok &= r.status_code == want
                ok &= want == 200 or r.json() == {"error": "context_overflow"}
            spoof = {"messages": body["messages"], "max_tokens": 16, "user_id": "bob"}
            logs = io.StringIO()
            with contextlib.redirect_stdout(logs):
                r = c.post("/v1/chat", json=spoof)
            users = [json.loads(line).get("user_id") for line in logs.getvalue().splitlines()
                     if '"request_complete"' in line]
            out.append("POST /v1/chat %s (key of user %r)\n-> %s; request_complete user_id: %s"
                       % (json.dumps(spoof), table[good_key]["user"], r.status_code, users))
            ok &= r.status_code == 200 and users == [table[good_key]["user"]]
    finally:
        gw.stop()
        mock.stop()
    out.append("RESULT %s" % ("PASS" if ok else "FAIL"))
    (run / "smoke.txt").write_text("\n\n".join(out) + "\n", encoding="utf-8")
    print("\n\n".join(out))
    raise SystemExit(0 if ok else 1)


if __name__ == "__main__":
    main()
