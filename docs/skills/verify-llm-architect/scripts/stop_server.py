#!/usr/bin/env python3
"""Ask a running serve_with_mock.py to stop now instead of waiting out --seconds.

Usage:
  python3 docs/skills/verify-llm-architect/scripts/stop_server.py <run>

Creates <run>/stop; serve_with_mock.py started with the same <run> sees it within
about 0.2 s, stops the gateway and the mock, and prints "stopped". Exit 0.
"""
import sys
from pathlib import Path


def main():
    if len(sys.argv) != 2:
        raise SystemExit(__doc__)
    run = Path(sys.argv[1]).resolve()
    run.mkdir(parents=True, exist_ok=True)
    (run / "stop").write_text("stop\n", encoding="utf-8")
    print("asked the server in %s to stop" % run)


if __name__ == "__main__":
    main()
