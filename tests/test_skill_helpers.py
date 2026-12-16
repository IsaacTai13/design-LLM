"""Tests for the verify skill's evidence helpers (run_logged.py, docker_probe.py)."""
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "docs" / "skills" / "verify-llm-architect" / "scripts"


def run_script(name, *args, env=None):
    return subprocess.run(
        [sys.executable, str(SCRIPTS / name), *args],
        capture_output=True, text=True, env=env, timeout=60,
    )


def test_run_logged_keeps_output_and_exit_code(tmp_path):
    run = tmp_path / "run"
    code = "print('hello'); import sys; sys.exit(3)"
    proc = run_script("run_logged.py", str(run), "driving", "--", sys.executable, "-c", code)
    assert proc.returncode == 3
    assert "hello" in proc.stdout
    log = (run / "driving.log").read_text(encoding="utf-8")
    assert "hello" in log
    assert log.rstrip().endswith("exit code 3")


def test_run_logged_appends_and_reports_missing_program(tmp_path):
    run = tmp_path / "run"
    run_script("run_logged.py", str(run), "d", "--", sys.executable, "-c", "print('one')")
    proc = run_script("run_logged.py", str(run), "d", "--", "no-such-program-xyz")
    assert proc.returncode == 127
    log = (run / "d.log").read_text(encoding="utf-8")
    assert "one" in log and "exit code 127" in log


def test_run_logged_usage_without_separator(tmp_path):
    proc = run_script("run_logged.py", str(tmp_path), "d", "echo")
    assert proc.returncode == 2


def test_docker_probe_without_docker_says_not_usable(tmp_path):
    env = {"PATH": str(tmp_path / "empty-bin"), "HOME": str(tmp_path)}
    proc = run_script("docker_probe.py", str(tmp_path / "run"), env=env)
    assert proc.returncode == 1
    saved = (tmp_path / "run" / "docker_probe.txt").read_text(encoding="utf-8")
    assert "docker usable: no (docker program not found)" in saved
