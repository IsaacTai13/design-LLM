"""Tests wait with MockControl.wait_until or events, never with sleep calls."""
import re
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
SLEEP_CALL = re.compile(r"\b(?:time|asyncio)\." + "sle" + r"ep\s*\(")


def test_no_sleep_calls_under_tests():
    offenders = []
    for path in sorted(TESTS_DIR.rglob("*.py")):
        if path.resolve() == Path(__file__).resolve():
            continue
        if SLEEP_CALL.search(path.read_text(encoding="utf-8", errors="replace")):
            offenders.append(str(path.relative_to(TESTS_DIR)))
    assert offenders == [], "use wait_until or an event instead of sleeping: %s" % offenders
