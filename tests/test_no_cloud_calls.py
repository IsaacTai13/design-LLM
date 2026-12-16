"""F10: no project code, script or test runs `cdk deploy`, `cdk destroy` or an `aws` command.

The user deploys by hand from docs/RUNBOOK.md. Markdown is not scanned (the runbook is full of those
commands on purpose). Python is read as code: only a call that RUNS something counts, so the teacher's
comments and docstrings that mention "cdk destroy" are not offences.
"""
import ast
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKIP_DIRS = {".git", "_brief", "node_modules", ".venv", "cdk.out", "__pycache__", ".pytest_cache", "docs"}
RUNNERS = {"run", "call", "check_call", "check_output", "Popen", "system", "popen", "create_subprocess_exec",
           "create_subprocess_shell", "execvp", "execv"}
SHELL_LINE = re.compile(r"^\s*(cdk\s+(deploy|destroy)\b|aws\s+\w+)")


def _runs_cloud_tool(call: ast.Call) -> bool:
    name = getattr(call.func, "attr", None) or getattr(call.func, "id", None)
    if name not in RUNNERS or not call.args:
        return False
    first = call.args[0]
    if isinstance(first, (ast.List, ast.Tuple)) and first.elts and isinstance(first.elts[0], ast.Constant):
        return str(first.elts[0].value) in ("aws", "cdk", "npx")
    if isinstance(first, ast.Constant) and isinstance(first.value, str):
        return bool(SHELL_LINE.match(first.value))
    return False


def test_no_deploy_or_aws_commands_in_code():
    offenders = []
    for path in ROOT.rglob("*"):
        rel = path.relative_to(ROOT)
        if not path.is_file() or SKIP_DIRS & set(rel.parts):
            continue
        if path.suffix == ".py":
            tree = ast.parse(path.read_text(encoding="utf-8"))
            offenders += [f"{rel}:{n.lineno}" for n in ast.walk(tree) if isinstance(n, ast.Call) and _runs_cloud_tool(n)]
        elif path.suffix in (".sh", ".yml", ".yaml"):
            for number, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
                if SHELL_LINE.match(line.lstrip("- ")) and not line.lstrip().startswith("#"):
                    offenders.append(f"{rel}:{number}")
    assert offenders == []


def test_the_scanner_does_catch_a_command(tmp_path):
    bad = ast.parse("import subprocess\nsubprocess.run(['cdk', 'deploy'])\nsubprocess.run('aws s3 ls', shell=True)\n")
    assert sum(_runs_cloud_tool(n) for n in ast.walk(bad) if isinstance(n, ast.Call)) == 2
