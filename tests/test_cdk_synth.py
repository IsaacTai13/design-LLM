"""F10: synth the stack in Python and read the CloudFormation it makes; no AWS account is used."""
import json
from pathlib import Path

import pytest

pytest.importorskip("aws_cdk")

import importlib.util  # noqa: E402

from aws_cdk import App, Environment  # noqa: E402
from aws_cdk.assertions import Template  # noqa: E402

STACK = Path(__file__).resolve().parent.parent / "cdk" / "stack.py"


def _module():
    spec = importlib.util.spec_from_file_location("design_stack", STACK)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _synth(**context) -> Template:
    app = App(context={"model_bucket": "test-bucket", "model_key": "model.gguf", **context})
    stack = _module().LlmServingStack(app, "TestStack", env=Environment(account="123456789012", region="us-east-1"))
    return Template.from_stack(stack)


@pytest.fixture(scope="module")
def template() -> Template:
    return _synth()


def _containers(template: Template, name: str) -> list:
    found = []
    for task in template.find_resources("AWS::ECS::TaskDefinition").values():
        for container in task["Properties"]["ContainerDefinitions"]:
            if container["Name"] == name:
                found.append((task["Properties"], container))
    assert len(found) == 1, name
    return found[0]


def _env(container: dict) -> dict:
    return {e["Name"]: e["Value"] for e in container.get("Environment", [])}


def _secrets(container: dict) -> dict:
    return {s["Name"]: s["ValueFrom"] for s in container.get("Secrets", [])}


def test_gateway_gets_its_settings_and_the_key_secret(template):
    _, gateway = _containers(template, "Gateway")
    env = _env(gateway)
    assert {k: env[k] for k in ("QUOTA_TOKENS_PER_MIN", "GATEWAY_SLOTS", "MAX_QUEUE", "QUEUE_WAIT_MS",
                                "OPEN_LOADTEST", "OPEN_LOADTEST_TOKENS_PER_MIN")} == {
        "QUOTA_TOKENS_PER_MIN": "10000", "GATEWAY_SLOTS": "4", "MAX_QUEUE": "4", "QUEUE_WAIT_MS": "500",
        "OPEN_LOADTEST": "true", "OPEN_LOADTEST_TOKENS_PER_MIN": "53760"}
    assert "design-llm/api-keys" in json.dumps(_secrets(gateway)["API_KEYS_JSON"])
    assert "INFERENCE_URL" in env  # the teacher's own settings are still there
    assert env["SAFETY_MODE"] == "input_output"  # not the teacher's off: the demo must not leak the secret word


def test_teacher_resources_kept(template):
    template.resource_count_is("AWS::ElasticLoadBalancingV2::LoadBalancer", 2)
    template.resource_count_is("AWS::EC2::NatGateway", 1)
    template.resource_count_is("AWS::CloudWatch::Dashboard", 1)
    template.has_resource_properties("AWS::CloudWatch::Dashboard", {"DashboardName": "info7375-llm-serving"})
    inference, _ = _containers(template, "Inference")
    assert (inference["Cpu"], inference["Memory"]) == ("4096", "8192")
    gateway, _ = _containers(template, "Gateway")
    assert (gateway["Cpu"], gateway["Memory"]) == ("512", "1024")
    template.resource_count_is("AWS::ECS::Service", 3)  # Inference, Gateway, Conversation
    counts = [svc["Properties"]["DesiredCount"] for svc in template.find_resources("AWS::ECS::Service").values()]
    assert counts == [1, 1, 1]


def test_rds(template):
    template.resource_count_is("AWS::RDS::DBInstance", 1)
    template.has_resource_properties("AWS::RDS::DBInstance", {
        "Engine": "postgres", "DBInstanceClass": "db.t4g.micro", "MultiAZ": False,
        "DeletionProtection": False, "PubliclyAccessible": False, "StorageEncrypted": True})
    db = next(iter(template.find_resources("AWS::RDS::DBInstance").values()))
    assert db["DeletionPolicy"] == "Delete"


def test_conversation_service(template):
    task, conv = _containers(template, "Conversation")
    assert conv["PortMappings"][0]["ContainerPort"] == 8001
    assert "GATEWAY_URL" in _env(conv)
    secrets = _secrets(conv)
    assert {"API_KEYS_JSON", "DB_HOST", "DB_PORT", "DB_USER", "DB_PASSWORD"} <= set(secrets)
    assert "design-llm/api-keys" in json.dumps(secrets["API_KEYS_JSON"])
    command = " ".join(conv["Command"])
    assert "DATABASE_URL=postgresql://$DB_USER:$DB_PASSWORD@$DB_HOST:$DB_PORT/conversations" in command
    assert "uvicorn app.main:app --host 0.0.0.0 --port 8001" in command
    template.has_resource_properties("AWS::ElasticLoadBalancingV2::Listener", {"Port": 8001, "Protocol": "HTTP"})
    template.has_resource_properties("AWS::ElasticLoadBalancingV2::TargetGroup", {"Port": 8001, "HealthCheckPath": "/health"})
    template.has_resource_properties("AWS::EC2::SecurityGroupIngress", {"FromPort": 5432, "ToPort": 5432, "IpProtocol": "tcp"})
    # the password has no punctuation, so it can sit inside the URL
    generated = [s["Properties"]["GenerateSecretString"] for s in template.find_resources("AWS::SecretsManager::Secret").values()
                 if "GenerateSecretString" in s["Properties"]]
    assert len(generated) == 1 and generated[0]["GenerateStringKey"] == "password"
    # Asked for as ExcludePunctuation. Listing all punctuation in ExcludeCharacters is refused by the real
    # Secrets Manager ("All characters of the desired type have been excluded"), which a synth cannot see.
    assert generated[0].get("ExcludePunctuation") is True
    assert not generated[0].get("ExcludeCharacters")
    # the secret is attached to the database, so RDS has something to read host and port from
    template.has_resource_properties("AWS::SecretsManager::SecretTargetAttachment", {"TargetType": "AWS::RDS::DBInstance"})


def test_safety_mode_can_still_be_turned_off():
    _, gateway = _containers(_synth(safety_mode="off"), "Gateway")
    assert _env(gateway)["SAFETY_MODE"] == "off"


def test_circuit_breaker_only_on_our_service(template):
    """A failed start must not hold the deploy for hours; the teacher's two services stay untouched."""
    with_breaker, without = [], []
    for service in template.find_resources("AWS::ECS::Service").values():
        config = service["Properties"].get("DeploymentConfiguration", {})
        breaker = config.get("DeploymentCircuitBreaker")
        task = json.dumps(service["Properties"]["TaskDefinition"])
        (with_breaker if breaker else without).append((task, breaker))
    assert len(with_breaker) == 1 and "Conversation" in with_breaker[0][0]
    assert with_breaker[0][1] == {"Enable": True, "Rollback": True}
    assert len(without) == 2 and not any("Conversation" in task for task, _ in without)


def test_gateway_count_must_be_one():
    with pytest.raises(Exception, match="gateway_count"):
        _synth(gateway_count="2")


def test_monitoring_additions_are_only_dashboard_and_alarms(template):
    # Four alarms, none of them notifies anyone (no AlarmActions): they only show a state in the console.
    alarms = template.find_resources("AWS::CloudWatch::Alarm")
    assert len(alarms) == 4
    for alarm in alarms.values():
        assert "AlarmActions" not in alarm["Properties"]
        assert alarm["Properties"]["TreatMissingData"] == "notBreaching"
    # A metric with a label is written as a metric query, so look for the names in the alarm text.
    text = json.dumps(alarms)
    for name in ("HTTPCode_Target_5XX_Count", "HTTPCode_ELB_5XX_Count", "CPUUtilization", "MemoryUtilization"):
        assert name in text, name


def test_dashboard_shows_errors_cpu_memory_and_database(template):
    body = json.dumps(template.find_resources("AWS::CloudWatch::Dashboard"))
    for needle in ("HTTPCode_Target_5XX_Count", "HTTPCode_ELB_5XX_Count", "CPUUtilization", "MemoryUtilization",
                   "AWS/RDS", "DatabaseConnections", "gateway CPU", "conversation memory"):
        assert needle in body, needle
