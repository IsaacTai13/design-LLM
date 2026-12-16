#!/usr/bin/env python3
"""One-shot check: start mock + gateway, send a JSON and an SSE chat, save evidence, stop.

Usage:
  python3 docs/skills/verify-design-llm/scripts/smoke.py <run>

Writes <run>/smoke.txt with each request and its response; exit code 0 when
the gateway answered 200 with the Shared-Specification JSON fields and an SSE
stream ending in type=done. The X-API-Key sent is a placeholder test value.
"""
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
    os.environ.update({"INFERENCE_URL": mock.base_url, "EMIT_METRICS": "false", "EXPOSE_DEBUG": "true"})
    gw = GatewayServer(load_gateway_module())
    out = []
    ok = True
    try:
        with httpx.Client(base_url=gw.base_url, headers={"X-API-Key": "key-alice"}, timeout=30) as c:
            body = {"messages": [{"role": "user", "content": "hello"}], "max_tokens": 16}
            r = c.post("/v1/chat", json=body)
            out.append("POST /v1/chat %s\n-> %s %s" % (json.dumps(body), r.status_code, r.text))
            fields = ["text", "blocked", "output_tokens", "thinking_tokens", "ttft_ms", "total_ms", "tokens_per_second"]
            ok &= r.status_code == 200 and all(f in r.json() for f in fields)
            body["stream"] = True
            r = c.post("/v1/chat", json=body)
            out.append("POST /v1/chat %s\n-> %s %s" % (json.dumps(body), r.status_code, r.text))
            ok &= r.status_code == 200 and '"type": "done"' in r.text.strip().splitlines()[-1]
    finally:
        gw.stop()
        mock.stop()
    out.append("RESULT %s" % ("PASS" if ok else "FAIL"))
    (run / "smoke.txt").write_text("\n\n".join(out) + "\n", encoding="utf-8")
    print("\n\n".join(out))
    raise SystemExit(0 if ok else 1)


if __name__ == "__main__":
    main()
