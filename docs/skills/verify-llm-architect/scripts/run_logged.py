#!/usr/bin/env python3
"""Run one command and keep its console output as evidence.

Usage:
  python3 docs/skills/verify-llm-architect/scripts/run_logged.py <run> <name> -- <command> [args...]

Runs <command> from the repository root, prints its output as it comes and appends to
<run>/<name>.log: the command line, every output line (stdout and stderr together) and a final
`exit code N` line. Exits with the command's own exit code, so the tool still shows failures.
A command that cannot be started (not installed) is logged as `exit code 127`.
"""
import subprocess
import sys
from pathlib import Path


def repo_root():
    here = Path(__file__).resolve()
    for parent in here.parents:
        if (parent / ".git").exists():
            return parent
    return Path.cwd()


def main(argv):
    if len(argv) < 4 or argv[2] != "--":
        print(__doc__.strip(), file=sys.stderr)
        return 2
    run = Path(argv[0])
    name, command = argv[1], argv[3:]
    run.mkdir(parents=True, exist_ok=True)
    log_path = run / f"{name}.log"
    with log_path.open("a", encoding="utf-8") as log:
        log.write("$ " + " ".join(command) + "\n")
        try:
            proc = subprocess.Popen(
                command, cwd=repo_root(), stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, text=True,
            )
        except OSError as exc:
            line = f"cannot start {command[0]}: {exc}"
            print(line)
            log.write(line + "\nexit code 127\n")
            return 127
        for line in proc.stdout:
            sys.stdout.write(line)
            log.write(line)
        code = proc.wait()
        log.write(f"exit code {code}\n")
    print(f"log saved to {log_path}")
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
