"""INFO7375 capstone: LLM serving stack ("Design Claude" core).

Architecture:
  Internet -> public ALB :80 -> Gateway (FastAPI, Fargate) -> internal ALB :8080
           -> Inference (llama.cpp llama-server, Fargate, CPU only)

The model file (GGUF) lives in an S3 bucket that is NOT managed by this stack,
so it survives cdk destroy and you do not re-upload ~1.3 GB every session.
An init container (ModelFetcher) copies the model from S3 into a task-local
volume before llama-server starts.

Every value marked SPEC: is a design decision. Override any of them at deploy
time without editing this file, for example:
  cdk deploy -c inference_slots=1 -c alb_idle_timeout_s=15
"""
import os

from aws_cdk import (
    CfnOutput,
    Duration,
    RemovalPolicy,
    Stack,
    aws_cloudwatch as cw,
    aws_ec2 as ec2,
    aws_ecr_assets as ecr_assets,
    aws_ecs as ecs,
    aws_elasticloadbalancingv2 as elbv2,
    aws_logs as logs,
    aws_s3 as s3,
)
from constructs import Construct

# Explicit mapping: CDK construct name -> services/ directory.
# Do not derive directory names with string manipulation (see Week 4 notes).
SERVICE_DIRS = {
    "Gateway": "gateway",
    "Inference": "inference",
    "ModelFetcher": "model_fetcher",
}
SERVICES_ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "services")

METRIC_NAMESPACE = "INFO7375/LLM"

# SPEC defaults. Each one can be overridden with -c name=value.
DEFAULTS = {
    # Inference tier sizing
    "inference_cpu": "4096",          # SPEC: Fargate vCPU units (4096 = 4 vCPU)
    "inference_memory": "8192",       # SPEC: MiB. Model + KV cache must fit.
    "inference_count": "1",           # SPEC: number of inference tasks
    "inference_slots": "4",           # SPEC: llama-server --parallel (decode slots)
    "inference_ctx": "8192",          # SPEC: total --ctx-size, SPLIT across slots
    "inference_threads": "4",         # SPEC: --threads, usually = vCPU count
    # Gateway tier sizing and behavior
    "gateway_cpu": "512",             # SPEC
    "gateway_memory": "1024",         # SPEC
    "gateway_count": "1",             # SPEC
    "inference_read_timeout_s": "60", # SPEC: max silence between upstream chunks
    "safety_mode": "off",             # SPEC: off | input | input_output
    "enable_thinking": "false",       # SPEC: Qwen3.5 thinking mode (Break bonus)
    # Network / lifecycle
    "alb_idle_timeout_s": "60",       # SPEC: applies to BOTH ALBs
    "health_grace_s": "240",          # SPEC: seconds before ECS trusts health checks
}


class LlmServingStack(Stack):
    def __init__(self, scope: Construct, construct_id: str, **kwargs) -> None:
        super().__init__(scope, construct_id, **kwargs)

        def ctx(name: str) -> str:
            value = self.node.try_get_context(name)
            return str(value) if value is not None else DEFAULTS[name]

        def ctx_int(name: str) -> int:
            return int(ctx(name))

        model_bucket_name = self.node.try_get_context("model_bucket")
        model_key = self.node.try_get_context("model_key")
        if not model_bucket_name or model_bucket_name.startswith("REPLACE"):
            raise ValueError(
                "Set model_bucket in cdk.json or pass -c model_bucket=NAME. "
                "See RUNBOOK.md step 2."
            )

        # ------------------------------------------------------------------
        # Network
        # ------------------------------------------------------------------
        vpc = ec2.Vpc(self, "Vpc", max_azs=2, nat_gateways=1)
        cluster = ecs.Cluster(self, "Cluster", vpc=vpc, container_insights=True)

        x86 = ecs.RuntimePlatform(
            cpu_architecture=ecs.CpuArchitecture.X86_64,
            operating_system_family=ecs.OperatingSystemFamily.LINUX,
        )

        def image_for(service: str) -> ecs.ContainerImage:
            return ecs.ContainerImage.from_asset(
                os.path.join(SERVICES_ROOT, SERVICE_DIRS[service]),
                platform=ecr_assets.Platform.LINUX_AMD64,
            )

        def log_group(name: str) -> logs.LogGroup:
            return logs.LogGroup(
                self,
                name + "Logs",
                retention=logs.RetentionDays.ONE_WEEK,
                removal_policy=RemovalPolicy.DESTROY,
            )

        idle_timeout = Duration.seconds(ctx_int("alb_idle_timeout_s"))

        # ------------------------------------------------------------------
        # Inference tier: ModelFetcher (init) + llama-server
        # ------------------------------------------------------------------
        model_bucket = s3.Bucket.from_bucket_name(self, "ModelBucket", model_bucket_name)

        inf_task = ecs.FargateTaskDefinition(
            self,
            "InferenceTask",
            cpu=ctx_int("inference_cpu"),
            memory_limit_mib=ctx_int("inference_memory"),
            runtime_platform=x86,
        )
        # Task-local scratch volume (Fargate ephemeral storage, 20 GiB default).
        inf_task.add_volume(name="models")
        model_bucket.grant_read(inf_task.task_role)

        inf_logs = log_group("Inference")

        fetcher = inf_task.add_container(
            "ModelFetcher",
            image=image_for("ModelFetcher"),
            essential=False,
            environment={
                "MODEL_BUCKET": model_bucket_name,
                "MODEL_KEY": model_key,
                "MODEL_PATH": "/models/model.gguf",
            },
            logging=ecs.LogDrivers.aws_logs(stream_prefix="fetcher", log_group=inf_logs),
        )
        fetcher.add_mount_points(
            ecs.MountPoint(container_path="/models", source_volume="models", read_only=False)
        )

        server = inf_task.add_container(
            "Inference",
            image=image_for("Inference"),
            essential=True,
            environment={
                "MODEL_PATH": "/models/model.gguf",
                "LLAMA_PARALLEL": ctx("inference_slots"),
                "LLAMA_CTX": ctx("inference_ctx"),
                "LLAMA_THREADS": ctx("inference_threads"),
                "LLAMA_PORT": "8080",
            },
            port_mappings=[ecs.PortMapping(container_port=8080)],
            logging=ecs.LogDrivers.aws_logs(stream_prefix="inference", log_group=inf_logs),
        )
        server.add_mount_points(
            ecs.MountPoint(container_path="/models", source_volume="models", read_only=True)
        )
        server.add_container_dependencies(
            ecs.ContainerDependency(
                container=fetcher,
                condition=ecs.ContainerDependencyCondition.SUCCESS,
            )
        )

        inf_sg = ec2.SecurityGroup(
            self, "InferenceSg", vpc=vpc, description="Inference tasks", allow_all_outbound=True
        )
        inf_service = ecs.FargateService(
            self,
            "InferenceService",
            cluster=cluster,
            task_definition=inf_task,
            desired_count=ctx_int("inference_count"),
            security_groups=[inf_sg],
            enable_execute_command=True,
            health_check_grace_period=Duration.seconds(ctx_int("health_grace_s")),
        )

        internal_alb = elbv2.ApplicationLoadBalancer(
            self,
            "InternalAlb",
            vpc=vpc,
            internet_facing=False,
            idle_timeout=idle_timeout,
        )
        inf_listener = internal_alb.add_listener(
            "InferenceListener",
            port=8080,
            protocol=elbv2.ApplicationProtocol.HTTP,  # explicit: non-standard port
            open=False,
        )
        inf_listener.add_targets(
            "InferenceTargets",
            port=8080,
            protocol=elbv2.ApplicationProtocol.HTTP,
            targets=[
                inf_service.load_balancer_target(
                    container_name="Inference", container_port=8080
                )
            ],
            health_check=elbv2.HealthCheck(
                path="/health",  # llama-server returns 503 while the model loads
                interval=Duration.seconds(15),
                timeout=Duration.seconds(5),
                healthy_threshold_count=2,
                unhealthy_threshold_count=3,
            ),
            deregistration_delay=Duration.seconds(30),
        )

        # ------------------------------------------------------------------
        # Gateway tier
        # ------------------------------------------------------------------
        gw_task = ecs.FargateTaskDefinition(
            self,
            "GatewayTask",
            cpu=ctx_int("gateway_cpu"),
            memory_limit_mib=ctx_int("gateway_memory"),
            runtime_platform=x86,
        )
        gw_task.add_container(
            "Gateway",
            image=image_for("Gateway"),
            essential=True,
            environment={
                "INFERENCE_URL": "http://{}:8080".format(internal_alb.load_balancer_dns_name),
                "INFERENCE_READ_TIMEOUT_S": ctx("inference_read_timeout_s"),
                "SAFETY_MODE": ctx("safety_mode"),
                "ENABLE_THINKING": ctx("enable_thinking"),
                "METRIC_NAMESPACE": METRIC_NAMESPACE,
                "EXPOSE_DEBUG": "true",
            },
            port_mappings=[ecs.PortMapping(container_port=8000)],
            logging=ecs.LogDrivers.aws_logs(stream_prefix="gateway", log_group=log_group("Gateway")),
        )
        gw_sg = ec2.SecurityGroup(
            self, "GatewaySg", vpc=vpc, description="Gateway tasks", allow_all_outbound=True
        )
        gw_service = ecs.FargateService(
            self,
            "GatewayService",
            cluster=cluster,
            task_definition=gw_task,
            desired_count=ctx_int("gateway_count"),
            security_groups=[gw_sg],
            enable_execute_command=True,
            health_check_grace_period=Duration.seconds(60),
        )
        internal_alb.connections.allow_from(
            gw_sg, ec2.Port.tcp(8080), "Gateway to internal ALB"
        )

        public_alb = elbv2.ApplicationLoadBalancer(
            self,
            "PublicAlb",
            vpc=vpc,
            internet_facing=True,
            idle_timeout=idle_timeout,
        )
        public_listener = public_alb.add_listener(
            "PublicListener", port=80, protocol=elbv2.ApplicationProtocol.HTTP, open=True
        )
        public_listener.add_targets(
            "GatewayTargets",
            port=8000,
            protocol=elbv2.ApplicationProtocol.HTTP,
            targets=[gw_service.load_balancer_target(container_name="Gateway", container_port=8000)],
            health_check=elbv2.HealthCheck(path="/health", interval=Duration.seconds(15)),
            deregistration_delay=Duration.seconds(30),
        )

        # ------------------------------------------------------------------
        # Dashboard
        # ------------------------------------------------------------------
        def alb_metric(alb, name, stat, label):
            return cw.Metric(
                namespace="AWS/ApplicationELB",
                metric_name=name,
                dimensions_map={"LoadBalancer": alb.load_balancer_full_name},
                statistic=stat,
                period=Duration.minutes(1),
                label=label,
            )

        def llm_metric(name, stat, label):
            return cw.Metric(
                namespace=METRIC_NAMESPACE,
                metric_name=name,
                dimensions_map={"Service": "gateway"},
                statistic=stat,
                period=Duration.minutes(1),
                label=label,
            )

        dashboard = cw.Dashboard(self, "Dashboard", dashboard_name="info7375-llm-serving")
        dashboard.add_widgets(
            cw.GraphWidget(
                title="Slots: busy vs queued (primary instrument)",
                left=[
                    llm_metric("SlotsBusy", "Maximum", "slots busy"),
                    llm_metric("RequestsQueued", "Maximum", "requests queued in llama-server"),
                ],
                width=12,
            ),
            cw.GraphWidget(
                title="Time to first token (ms)",
                left=[
                    llm_metric("TTFTms", "p50", "TTFT p50"),
                    llm_metric("TTFTms", "p99", "TTFT p99"),
                ],
                width=12,
            ),
        )
        dashboard.add_widgets(
            cw.GraphWidget(
                title="Output tokens/s per request (avg) and inference CPU",
                left=[llm_metric("OutputTokensPerSecond", "Average", "tok/s per request")],
                right=[inf_service.metric_cpu_utilization(period=Duration.minutes(1))],
                width=12,
            ),
            cw.GraphWidget(
                title="Rejections and errors",
                left=[
                    llm_metric("SafetyBlocks", "Sum", "safety blocks"),
                    llm_metric("UpstreamErrors", "Sum", "upstream errors"),
                    alb_metric(public_alb, "HTTPCode_ELB_504_Count", "Sum", "public ALB 504"),
                    alb_metric(public_alb, "HTTPCode_ELB_502_Count", "Sum", "public ALB 502"),
                ],
                width=12,
            ),
        )
        dashboard.add_widgets(
            cw.GraphWidget(
                title="ALB target response time p99 (s)",
                left=[
                    alb_metric(public_alb, "TargetResponseTime", "p99", "public ALB (gateway)"),
                    alb_metric(internal_alb, "TargetResponseTime", "p99", "internal ALB (inference)"),
                ],
                width=24,
            ),
        )

        # ------------------------------------------------------------------
        # Outputs
        # ------------------------------------------------------------------
        CfnOutput(self, "PublicAlbDns", value=public_alb.load_balancer_dns_name)
        CfnOutput(self, "ClusterName", value=cluster.cluster_name)
        CfnOutput(self, "GatewayServiceName", value=gw_service.service_name)
        CfnOutput(self, "InferenceServiceName", value=inf_service.service_name)
        CfnOutput(
            self,
            "DashboardUrl",
            value="https://{}.console.aws.amazon.com/cloudwatch/home?region={}#dashboards:name=info7375-llm-serving".format(
                self.region, self.region
            ),
        )

        # ==================================================================
        # design-LLM additions (F10). Everything above this line is the teacher's file, byte for byte
        # (tests/test_cdk_additive.py); only this block and the DESIGN_DEFAULTS at the end are ours.
        # ==================================================================
        from aws_cdk import aws_rds as rds, aws_secretsmanager as secretsmanager

        def design(name: str) -> str:
            return design_value(self, name)

        # N4: one Gateway only. Quota and queue live in its memory, so a second one would split both.
        if ctx_int("gateway_count") != 1:
            raise ValueError("gateway_count must be 1: the quota and the queue are kept in one Gateway's memory (N4)")

        # The key table is a secret that lives OUTSIDE this stack (created by hand from api_keys.json, see
        # docs/RUNBOOK.md), so cdk destroy never deletes it and no key is written into any file here.
        api_keys_secret = secretsmanager.Secret.from_secret_name_v2(self, "ApiKeysSecret", design("api_keys_secret_name"))
        ecs_api_keys = ecs.Secret.from_secrets_manager(api_keys_secret)

        gw_container = gw_task.default_container
        for env_name in ("QUOTA_TOKENS_PER_MIN", "GATEWAY_SLOTS", "MAX_QUEUE", "QUEUE_WAIT_MS",
                         "OPEN_LOADTEST", "OPEN_LOADTEST_TOKENS_PER_MIN"):
            gw_container.add_environment(env_name, design(env_name.lower()))
        gw_container.add_secret("API_KEYS_JSON", ecs_api_keys)
        # The teacher's default is safety_mode=off, and then the model can say the secret word on screen
        # during the demo. Ours defaults to input_output; `-c safety_mode=off` still turns it off. Setting
        # it again here replaces the teacher's value in the same container (a map assignment).
        gw_container.add_environment("SAFETY_MODE", design("safety_mode"))

        # The database password is made by Secrets Manager. No punctuation at all, because the start command
        # below puts it into a postgresql:// URL. It is asked for as ExcludePunctuation: listing every
        # punctuation character in ExcludeCharacters makes Secrets Manager answer "All characters of the
        # desired type have been excluded" and the whole deploy rolls back (2026-12-16).
        db_secret = secretsmanager.Secret(
            self,
            "ConversationDbSecret",
            description="Conversation database login (generated)",
            generate_secret_string=secretsmanager.SecretStringGenerator(
                secret_string_template='{"username":"conv"}',
                generate_string_key="password",
                exclude_punctuation=True,
                password_length=30,
            ),
            removal_policy=RemovalPolicy.DESTROY,
        )

        # Person A's conversation service and its database (minimum size, deleted with the stack).
        db = rds.DatabaseInstance(
            self,
            "ConversationDb",
            engine=rds.DatabaseInstanceEngine.postgres(version=rds.PostgresEngineVersion.VER_16),
            instance_type=ec2.InstanceType.of(ec2.InstanceClass.BURSTABLE4_GRAVITON, ec2.InstanceSize.MICRO),
            vpc=vpc,
            vpc_subnets=ec2.SubnetSelection(subnet_type=ec2.SubnetType.PRIVATE_WITH_EGRESS),
            allocated_storage=20,
            multi_az=False,
            publicly_accessible=False,
            deletion_protection=False,
            delete_automated_backups=True,
            storage_encrypted=True,  # no extra cost; the synth check warns without it
            removal_policy=RemovalPolicy.DESTROY,
            database_name="conversations",
            credentials=rds.Credentials.from_secret(db_secret),
        )

        conv_task = ecs.FargateTaskDefinition(
            self, "ConversationTask", cpu=512, memory_limit_mib=1024, runtime_platform=x86
        )
        conv_task.add_container(
            "Conversation",
            image=ecs.ContainerImage.from_asset(
                os.path.join(SERVICES_ROOT, "conversation"),
                platform=ecr_assets.Platform.LINUX_AMD64,
            ),
            essential=True,
            environment={
                # The conversation service calls the Gateway through the public ALB, like any client.
                "GATEWAY_URL": "http://{}".format(public_alb.load_balancer_dns_name),
            },
            secrets={
                # db.secret, not db_secret: it is the copy attached to the database, so host and port are in it
                # and the service waits for the attachment before its tasks start.
                "API_KEYS_JSON": ecs_api_keys,
                "DB_HOST": ecs.Secret.from_secrets_manager(db.secret, "host"),
                "DB_PORT": ecs.Secret.from_secrets_manager(db.secret, "port"),
                "DB_USER": ecs.Secret.from_secrets_manager(db.secret, "username"),
                "DB_PASSWORD": ecs.Secret.from_secrets_manager(db.secret, "password"),
            },
            command=[
                "sh", "-c",
                "export DATABASE_URL=postgresql://$DB_USER:$DB_PASSWORD@$DB_HOST:$DB_PORT/conversations "
                "&& exec uvicorn app.main:app --host 0.0.0.0 --port 8001",
            ],
            port_mappings=[ecs.PortMapping(container_port=8001)],
            logging=ecs.LogDrivers.aws_logs(stream_prefix="conversation", log_group=log_group("Conversation")),
        )
        conv_sg = ec2.SecurityGroup(
            self, "ConversationSg", vpc=vpc, description="Conversation tasks", allow_all_outbound=True
        )
        conv_service = ecs.FargateService(
            self,
            "ConversationService",
            cluster=cluster,
            task_definition=conv_task,
            desired_count=1,
            security_groups=[conv_sg],
            enable_execute_command=True,
            health_check_grace_period=Duration.seconds(120),
            # Without it a container that never starts keeps the deploy waiting for hours (CloudFormation
            # gives up only after about 3). Only on OUR service: the teacher's two stay as they were.
            circuit_breaker=ecs.DeploymentCircuitBreaker(rollback=True),
        )
        db.connections.allow_from(conv_sg, ec2.Port.tcp(5432), "Conversation to its database")
        conv_listener = public_alb.add_listener(
            "ConversationListener", port=8001, protocol=elbv2.ApplicationProtocol.HTTP, open=True
        )
        conv_listener.add_targets(
            "ConversationTargets",
            port=8001,
            protocol=elbv2.ApplicationProtocol.HTTP,
            targets=[conv_service.load_balancer_target(container_name="Conversation", container_port=8001)],
            health_check=elbv2.HealthCheck(path="/health", interval=Duration.seconds(15)),
            deregistration_delay=Duration.seconds(30),
        )
        # ------------------------------------------------------------------
        # More CloudWatch: errors, CPU/memory of every service, the database, and four alarms.
        # Why: the teacher's dashboard has no 503 count and only the inference CPU, so a
        # load test could not be read from it. Everything here is a CloudWatch setting that
        # AWS already records (no task, image or ALB changes); the alarms send no notification.
        # ------------------------------------------------------------------
        def alb_count(alb_name_metric: str, label: str):
            return alb_metric(public_alb, alb_name_metric, "Sum", label)

        dashboard.add_widgets(
            cw.GraphWidget(
                title="Rejections and errors from the ALB (gateway 503 / 502 sit in Target 5XX)",
                left=[
                    alb_count("HTTPCode_Target_5XX_Count", "Target 5XX (gateway answered 503, 502, 504)"),
                    alb_count("HTTPCode_ELB_5XX_Count", "ELB 5XX (ALB answered: no healthy target)"),
                    alb_count("HTTPCode_Target_4XX_Count", "Target 4XX (400, 401, 429)"),
                    alb_count("HTTPCode_Target_2XX_Count", "Target 2XX (served)"),
                ],
                width=24,
            ),
        )
        dashboard.add_widgets(
            cw.GraphWidget(
                title="Inference: CPU and memory (% of the task; CPU near 100% = the 4 vCPU are the limit)",
                left=[
                    inf_service.metric_cpu_utilization(period=Duration.minutes(1), label="inference CPU"),
                    inf_service.metric_memory_utilization(period=Duration.minutes(1), label="inference memory"),
                ],
                width=12,
            ),
            cw.GraphWidget(
                title="Gateway and conversation service: CPU and memory",
                left=[
                    gw_service.metric_cpu_utilization(period=Duration.minutes(1), label="gateway CPU"),
                    gw_service.metric_memory_utilization(period=Duration.minutes(1), label="gateway memory"),
                    conv_service.metric_cpu_utilization(period=Duration.minutes(1), label="conversation CPU"),
                    conv_service.metric_memory_utilization(period=Duration.minutes(1), label="conversation memory"),
                ],
                width=12,
            ),
        )
        dashboard.add_widgets(
            cw.GraphWidget(
                title="Conversation database: CPU and connections",
                left=[db.metric_cpu_utilization(period=Duration.minutes(1), label="DB CPU %")],
                right=[db.metric_database_connections(period=Duration.minutes(1), label="DB connections")],
                width=24,
            ),
        )

        # Alarms only change a state shown in the console; no SNS topic, so nobody is notified.
        # Missing data is "not breaching": an idle service sends no ALB or load data.
        def make_alarm(alarm_id, metric, threshold, periods, description):
            metric.create_alarm(
                self,
                alarm_id,
                threshold=threshold,
                evaluation_periods=periods,
                datapoints_to_alarm=periods,
                comparison_operator=cw.ComparisonOperator.GREATER_THAN_OR_EQUAL_TO_THRESHOLD,
                treat_missing_data=cw.TreatMissingData.NOT_BREACHING,
                alarm_description=description,
            )

        make_alarm("AlarmGateway5xx", alb_count("HTTPCode_Target_5XX_Count", "Target 5XX"), 10, 1,
                   "Gateway answered 10 or more 5XX in one minute (503 overloaded, 502 upstream, 504 timeout).")
        make_alarm("AlarmAlbNoTarget", alb_count("HTTPCode_ELB_5XX_Count", "ELB 5XX"), 1, 1,
                   "The ALB itself answered 5XX: a service has no healthy target (task stopped or starting).")
        make_alarm("AlarmInferenceCpu", inf_service.metric_cpu_utilization(period=Duration.minutes(1)), 90, 3,
                   "Inference CPU at 90% or more for 3 minutes: the 4 vCPU are saturated (full load).")
        make_alarm("AlarmInferenceMemory", inf_service.metric_memory_utilization(period=Duration.minutes(1)), 85, 3,
                   "Inference memory at 85% or more for 3 minutes: the model and KV cache are near the 8 GB limit.")

        CfnOutput(self, "ConversationUrl", value="http://{}:8001".format(public_alb.load_balancer_dns_name))
        CfnOutput(self, "ApiKeysSecretName", value=design("api_keys_secret_name"))


# design-LLM settings (F10, F11). Kept apart from the teacher's DEFAULTS above, which stay as they were.
DESIGN_DEFAULTS = {
    "safety_mode": "input_output",             # the teacher's default is off: the model may leak the secret word
    "api_keys_secret_name": "design-llm/api-keys",
    "quota_tokens_per_min": "10000",           # per-key token quota per minute (Gateway default)
    "gateway_slots": "4",                      # = inference_slots: how many requests run at once
    "max_queue": "4",                          # waiting places; the 9th request gets 503 at once
    "queue_wait_ms": "500",                    # how long a queued request waits before 503
    "open_loadtest": "true",                   # F11: the classroom's Artillery sends no key; on in the cloud
    "open_loadtest_tokens_per_min": "53760",   # the TA key's quota (docs/RUNBOOK.md has the formula)
}


def design_value(stack: Stack, name: str) -> str:
    """A design-LLM setting: `-c name=value` wins over DESIGN_DEFAULTS (same rule as the teacher's ctx)."""
    value = stack.node.try_get_context(name)
    return str(value) if value is not None else DESIGN_DEFAULTS[name]
