# Cloud deploy configuration (synth only)

## Sub-features

- `cdk/stack.py` keeps the teacher's 360 lines unchanged; design-LLM's lines are appended at the end
  (`tests/test_cdk_additive.py` checks the first bytes against the teacher's hash).
- The Gateway container gets `QUOTA_TOKENS_PER_MIN`, `GATEWAY_SLOTS`, `MAX_QUEUE`, `QUEUE_WAIT_MS`,
  `OPEN_LOADTEST`, `OPEN_LOADTEST_TOKENS_PER_MIN`, and the secret `design-llm/api-keys` (made by hand,
  outside the stack) as `API_KEYS_JSON`.
- The conversation service (port 8001 on the public ALB, health `/health`) and a minimum-size Postgres
  (`db.t4g.micro`, single AZ, deleted with the stack) are added. It reads `API_KEYS_JSON` from the same secret.
- `gateway_count` other than 1 stops the synth with a message naming `gateway_count`.
- The gateway reads `API_KEYS_JSON` (wins over `API_KEYS_FILE`; bad JSON stops the start).
- agent-loop never deploys: deploying and measuring on AWS is by hand, `docs/RUNBOOK.md` section 7.

## How to get to it (user POV)

Nothing runs in the cloud here. You can make the CloudFormation locally and read it.

## Driving it

Preconditions: `pip install -r cdk/requirements.txt` (or `uv run --with aws-cdk-lib --with constructs`).

- `python -m pytest tests/test_cdk_synth.py tests/test_cdk_additive.py -q` → all pass, none skipped.
- `cd cdk && cdk synth --no-lookups -c model_bucket=test-bucket -c model_key=model.gguf --quiet --output <run>/cdk-out`
  → exit code 0. Then look for `QUOTA_TOKENS_PER_MIN`, `OPEN_LOADTEST` and `API_KEYS_JSON` in
  `<run>/cdk-out/LlmServingStack.template.json`.
- `cdk synth -c gateway_count=2 ...` → fails with a message about `gateway_count`.
