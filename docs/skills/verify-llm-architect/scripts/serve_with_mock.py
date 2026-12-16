#!/usr/bin/env python3
"""Start the mock llama-server and the gateway together, for manual driving.

Usage:
  python3 docs/skills/verify-llm-architect/scripts/serve_with_mock.py <run> [--port 8000] [--seconds 120]

Uses <run>/api_keys.json as API_KEYS_FILE (copied from api_keys.example.json
if it does not exist yet). Writes <run>/urls.txt (gateway and mock URLs) and <run>/gateway.log, serves
until --seconds pass, <run>/stop appears (stop_server.py <run> creates it) or
Ctrl-C, then stops both. The mock replies at once
(mode 'auto', 4 tokens). Needs the packages in requirements-dev.txt.
"""
import argparse
import os
import sys
import threading
from pathlib import Path


def repo_root():
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / ".git").exists():
            return parent
    raise SystemExit("cannot find the repository root (.git)")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("run")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--seconds", type=float, default=120)
    args = ap.parse_args()
    root = repo_root()
    sys.path.insert(0, str(root))
    run = Path(args.run).resolve()
    run.mkdir(parents=True, exist_ok=True)

    from tests.mock_llama import start_mock_llama

    mock = start_mock_llama()
    mock.control.mode = "auto"
    keys_file = run / "api_keys.json"
    if not keys_file.exists():
        keys_file.write_text((root / "api_keys.example.json").read_text(encoding="utf-8"), encoding="utf-8")
    os.environ.update({"INFERENCE_URL": mock.base_url, "EMIT_METRICS": "false", "EXPOSE_DEBUG": "true",
                       "API_KEYS_FILE": str(keys_file)})

    import uvicorn
    from tests.gateway_server import load_gateway_module

    module = load_gateway_module()
    server = uvicorn.Server(uvicorn.Config(module.app, host="127.0.0.1", port=args.port, log_level="info"))
    gateway_url = "http://127.0.0.1:%d" % args.port
    (run / "urls.txt").write_text("gateway %s\nmock %s\n" % (gateway_url, mock.base_url), encoding="utf-8")
    print("gateway", gateway_url, "mock", mock.base_url, flush=True)
    stop_file = run / "stop"
    if stop_file.exists():
        stop_file.unlink()
    done = threading.Event()

    def watch():
        # stop at --seconds or as soon as <run>/stop exists, whichever comes first
        deadline = threading.Event()
        timer = threading.Timer(args.seconds, deadline.set)
        timer.start()
        while not (deadline.is_set() or done.is_set() or stop_file.exists()):
            done.wait(0.2)
        timer.cancel()
        server.should_exit = True

    watcher = threading.Thread(target=watch, daemon=True)
    watcher.start()
    try:
        server.run()
    finally:
        done.set()
        mock.stop()
        print("stopped", flush=True)


if __name__ == "__main__":
    main()
