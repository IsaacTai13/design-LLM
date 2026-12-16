#!/usr/bin/env python3
"""Start the mock llama-server and the gateway together, for manual driving.

Usage:
  python3 docs/skills/verify-llm-architect/scripts/serve_with_mock.py <run> [--port 8000] [--seconds 120]
      [--hold-after N]

Uses <run>/api_keys.json as API_KEYS_FILE (copied from api_keys.example.json
if it does not exist yet). Writes <run>/urls.txt (gateway and mock URLs) and <run>/gateway.log, serves
until --seconds pass, <run>/stop appears (stop_server.py <run> creates it) or
Ctrl-C, then stops both. The mock replies at once
(mode 'auto', 4 tokens). With --hold-after N it sends N tokens of every reply
and then holds (never finishes), so a client can hang up mid-answer; N=0 holds
before the first token. <run>/mock_counters.json is rewritten every 0.2 s with
the mock's in_flight, completed and upstream_disconnects counters.
Needs the packages in requirements-dev.txt.
"""
import argparse
import json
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
    ap.add_argument("--hold-after", type=int, default=None,
                    help="send this many tokens per reply, then hold until the client hangs up")
    args = ap.parse_args()
    root = repo_root()
    sys.path.insert(0, str(root))
    run = Path(args.run).resolve()
    run.mkdir(parents=True, exist_ok=True)

    from tests.mock_llama import start_mock_llama

    mock = start_mock_llama()
    if args.hold_after is None:
        mock.control.mode = "auto"
    else:
        mock.control.mode = "hold"
        mock.control.tokens_per_reply = args.hold_after + 4
        mock.control.hold_after_tokens = args.hold_after if args.hold_after > 0 else None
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
    counters_file = run / "mock_counters.json"

    def write_counters():
        ctl = mock.control
        with ctl.cond:
            counts = {"in_flight": ctl.in_flight, "completed": ctl.completed,
                      "upstream_disconnects": ctl.upstream_disconnects}
        counters_file.write_text(json.dumps(counts) + "\n", encoding="utf-8")

    def watch():
        # stop at --seconds or as soon as <run>/stop exists, whichever comes first
        deadline = threading.Event()
        timer = threading.Timer(args.seconds, deadline.set)
        timer.start()
        while not (deadline.is_set() or done.is_set() or stop_file.exists()):
            write_counters()
            done.wait(0.2)
        timer.cancel()
        server.should_exit = True

    watcher = threading.Thread(target=watch, daemon=True)
    watcher.start()
    try:
        server.run()
    finally:
        done.set()
        write_counters()
        mock.stop()
        print("stopped", flush=True)


if __name__ == "__main__":
    main()
