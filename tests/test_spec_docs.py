"""Shared-Specification v1.1 and the spec-sync docs keep the agreed wire rules and numbers."""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SPEC = ROOT / "docs" / "Shared-Specification.md"
RESPONSE = ROOT / "docs" / "spec-sync" / "person-b-response-2026-12-16.md"
SYNC_README = ROOT / "docs" / "spec-sync" / "README.md"
COMPOSE = ROOT / "docker-compose.yml"

# Capacity numbers of sections 3 and 5 that v1.1 must not change.
SECTION3_NUMBERS = ["8,192", "4 個 slots", "2,048", "1,536", "256 給系統提示與模板", "256 給輸出"]
SECTION5_NUMBERS = ["4 個 slots", "500 ms", "另排 4 筆"]
ERROR_CODES = ["401 invalid_api_key", "400 context_overflow", "429 rate_limited",
               "503 overloaded", "504 timeout", "502 upstream"]
MARKS = ["①", "②", "③", "④", "⑤", "⑥"]


def _sections():
    """Map each ①..⑥ mark to the text of its level-2 section."""
    text = SPEC.read_text(encoding="utf-8")
    parts = re.split(r"^## ", text, flags=re.M)
    found = {}
    for part in parts[1:]:
        for mark in MARKS:
            if part.startswith(mark):
                found[mark] = part
    return text, found


def test_spec_has_all_sections_in_order():
    text, found = _sections()
    assert text.splitlines()[0].startswith("# ") and "v1.2" in text.splitlines()[0]
    assert sorted(found) == MARKS
    positions = [text.index("## " + mark) for mark in MARKS]
    assert positions == sorted(positions)
    assert text.index("## Changelog") > positions[-1]


def test_capacity_numbers_unchanged():
    _, found = _sections()
    assert [n for n in SECTION3_NUMBERS if n not in found["③"]] == []
    assert [n for n in SECTION5_NUMBERS if n not in found["⑤"]] == []


def test_error_table_lists_every_code():
    _, found = _sections()
    assert [c for c in ERROR_CODES if c not in found["④"]] == []
    assert '{"error":"blocked","reason"' in found["④"]
    assert '{"type":"error","error":"timeout"}' in found["④"]
    assert "串流不會收到 HTTP 504" in found["④"]


def test_single_key_is_not_a_requirement():
    _, found = _sections()
    s2 = found["②"]
    assert "X-API-Key" in s2 and "轉交 B" in s2 and "已知限制" in s2
    for line in s2.splitlines():
        if "X-Service-Key" in line:
            assert not re.search(r"必須|需帶|required", line, re.I), line


def test_response_answers_all_fourteen_items():
    text = RESPONSE.read_text(encoding="utf-8")
    numbers = re.findall(r"^\|\s*(\d{1,2})\s*\|", text, flags=re.M)
    assert sorted(int(n) for n in numbers) == list(range(1, 15))
    assert "規格變動公告" in text


def test_records_and_compose():
    readme = SYNC_README.read_text(encoding="utf-8")
    assert "person-a-findings-2026-12-15.md" in readme
    assert "person-b-response-2026-12-16.md" in readme
    assert "GATEWAY_API_KEY" not in COMPOSE.read_text(encoding="utf-8")
