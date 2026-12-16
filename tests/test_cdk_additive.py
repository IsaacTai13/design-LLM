"""F10: cdk/stack.py is the teacher's file with design-LLM's lines only added at the very end."""
import hashlib
import json
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
STACK = ROOT / "cdk" / "stack.py"
MANIFEST = ROOT / "tests" / "fixtures" / "w12_manifest.json"
# The teacher's W12 stack.py is 14,437 bytes (360 lines): a constant, not measured from our file, so
# an edit above the appended block cannot move the line this test checks.
ORIGINAL_STACK_BYTES = 14437
# The teacher's DEFAULTS as shipped (14 values).
TEACHER_DEFAULTS = {
    "inference_cpu": "4096", "inference_memory": "8192", "inference_count": "1", "inference_slots": "4",
    "inference_ctx": "8192", "inference_threads": "4", "gateway_cpu": "512", "gateway_memory": "1024",
    "gateway_count": "1", "inference_read_timeout_s": "60", "safety_mode": "off", "enable_thinking": "false",
    "alb_idle_timeout_s": "60", "health_grace_s": "240",
}


def test_stack_append_only():
    data = STACK.read_bytes()
    assert len(data) > ORIGINAL_STACK_BYTES, "design-LLM's lines are appended after the teacher's"
    expected = json.loads(MANIFEST.read_text(encoding="utf-8"))["cdk/stack.py"]
    assert hashlib.sha256(data[:ORIGINAL_STACK_BYTES]).hexdigest() == expected
    appended = data[ORIGINAL_STACK_BYTES:].decode("utf-8")
    first = next(line for line in appended.splitlines() if line.strip())
    assert first.startswith("        "), "the first added line stays inside LlmServingStack.__init__ (8 spaces)"


def test_defaults_unchanged():
    pytest.importorskip("aws_cdk")
    import importlib.util
    spec = importlib.util.spec_from_file_location("design_stack", STACK)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.DEFAULTS == TEACHER_DEFAULTS
    assert module.DESIGN_DEFAULTS["api_keys_secret_name"] == "design-llm/api-keys"
    # the new values are read by their own function, at the end of the file
    source = STACK.read_text(encoding="utf-8")
    assert source.index("DESIGN_DEFAULTS = {") > source.index("CfnOutput(self, \"ApiKeysSecretName\"")
    assert "def design_value(" in source
