"""F13: the runbook has the deploy, check, measure and clean-up steps; the real AWS run is the user's."""
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
RUNBOOK = (ROOT / "docs" / "RUNBOOK.md").read_text(encoding="utf-8")
RECORD = ROOT / "docs" / "calibration" / "aws-capacity.md"
TEMPLATE = ROOT / "docs" / "calibration" / "aws-capacity.template.md"


def _section(title_start: str) -> str:
    match = re.search(r"^#{2,3} " + re.escape(title_start) + r".*?(?=^#{2,3} |\Z)", RUNBOOK, re.M | re.S)
    assert match, title_start
    return match.group(0)


def test_cost_and_teardown_come_first():
    first = re.search(r"^## (.+)$", RUNBOOK, re.M).group(1)
    assert first == "費用與拆除"
    cost = _section("費用與拆除")
    for resource in ("推論", "Gateway", "對話服務", "NAT", "ALB", "RDS", "合計"):
        assert resource in cost
    assert "依公開牌價估算" in cost and "未實測" in cost
    assert "建議拆除日期：______" in cost
    assert "aws ecs update-service" in cost and "--desired-count 0" in cost
    assert "cdk destroy" in cost
    assert "design-llm/api-keys" in cost and "aws secretsmanager delete-secret" in cost
    assert "bucket" in cost and "stack 裡" in cost


def test_the_account_is_checked_by_the_user():
    text = _section("7.1")
    assert "AWS_PROFILE" in text and "aws sts get-caller-identity" in text
    assert "agent-loop 不使用你的 AWS 帳號" in text


def test_deploy_steps():
    text = _section("7.2")
    for part in ("aws s3 ls", "Qwen3.5-2B", "aws secretsmanager create-secret", "design-llm/api-keys",
                 "cdk deploy -c model_bucket=", "describe-target-health", "PublicAlbDns"):
        assert part in text, part


def test_the_model_upload_is_explained():
    text = _section("7.2")
    for part in ("aws s3 mb", "aws s3 cp", "models/Qwen3.5-2B-Q4_K_M.gguf", "scripts/seed.py", "model_key"):
        assert part in text, part


def test_three_key_checks():
    text = _section("7.3")
    assert text.count("curl ") >= 3
    for part in ("200", "401", "不帶 key", "只測「不帶 key 回 200」不算通過"):
        assert part in text, part


def test_classroom_load_test_and_status_counts():
    text = _section("7.4")
    assert "artillery run" in text and "load-test/classroom/load-test-containment.yml" in text
    for code in ("200", "401", "429", "503", "504"):
        assert code in text
    assert "成功率門檻" in text


def test_capacity_steps_say_one_machine_four_slots():
    text = _section("7.5")
    for part in ("1 台推論", "4 個 slot", "--slots 4", "跑 3 次取平均", "TTFT", "0.5 倍", "3 倍", "±20%", "arrivalCount"):
        assert part in text, part


def test_three_ways_to_finish():
    text = _section("7.6")
    for part in ("保留", "推論降到 0", "完全拆除", "NAT 和兩個 ALB 在推論降到 0 後仍然計費"):
        assert part in text, part


def test_the_old_placeholder_is_gone():
    assert "待 AWS 會議決定" not in RUNBOOK


def test_aws_capacity_template_has_the_fields():
    text = TEMPLATE.read_text(encoding="utf-8")
    for part in ("1 台", "4 個 slot", "--slots 4", "200", "401", "429", "503", "504"):
        assert part in text, part


def test_aws_capacity_record():
    if not RECORD.exists():
        pytest.skip("docs/calibration/aws-capacity.md is filled in by hand after a real run; not a merge gate")
    text = RECORD.read_text(encoding="utf-8")
    for part in ("1 台", "4 個 slot", "--slots 4", "200", "401", "429", "503", "504"):
        assert part in text, part
