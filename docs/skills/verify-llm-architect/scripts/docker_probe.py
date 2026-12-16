#!/usr/bin/env python3
"""Check, without changing anything in the repository, whether Docker can run here.

Usage:
  python3 docs/skills/verify-llm-architect/scripts/docker_probe.py <run>

Checks three things and writes them to <run>/docker_probe.txt (also printed):
  1. the `docker` program is on PATH;
  2. Docker's own folder (~/.docker, or $DOCKER_CONFIG) accepts a new file — a sandbox that
     blocks it makes `docker compose up --build` fail with
     "failed to update builder last activity time ... operation not permitted";
  3. `docker info` reaches a running daemon.
Last line: `docker usable: yes` (exit 0) or `docker usable: no (<reason>)` (exit 1).
Creates nothing at the repository root, so run it before copying api_keys.json.
"""
import os
import subprocess
import sys
import tempfile
from pathlib import Path
import shutil


def check():
    lines = []
    docker = shutil.which("docker")
    lines.append(f"docker program: {docker or 'not found'}")
    if not docker:
        return lines, "docker program not found"
    config = Path(os.environ.get("DOCKER_CONFIG") or Path.home() / ".docker")
    try:
        config.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=config, prefix=".probe-"):
            pass
        lines.append(f"docker folder {config}: writable")
    except OSError as exc:
        lines.append(f"docker folder {config}: not writable ({exc.strerror or exc})")
        return lines, f"{config} is not writable (sandbox?)"
    try:
        proc = subprocess.run(
            [docker, "info", "--format", "{{.ServerVersion}}"],
            capture_output=True, text=True, timeout=30,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        lines.append(f"docker info: {exc}")
        return lines, "docker info did not finish"
    out = (proc.stdout or proc.stderr).strip().splitlines()
    lines.append(f"docker info: exit code {proc.returncode}; {out[-1] if out else ''}")
    if proc.returncode != 0:
        return lines, "no running Docker daemon"
    return lines, None


def main(argv):
    if len(argv) != 1:
        print(__doc__.strip(), file=sys.stderr)
        return 2
    run = Path(argv[0])
    run.mkdir(parents=True, exist_ok=True)
    lines, reason = check()
    lines.append("docker usable: yes" if reason is None else f"docker usable: no ({reason})")
    text = "\n".join(lines) + "\n"
    print(text, end="")
    (run / "docker_probe.txt").write_text(text, encoding="utf-8")
    return 0 if reason is None else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
