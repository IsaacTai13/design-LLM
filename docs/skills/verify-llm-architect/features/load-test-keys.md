# Load-test keys, throughput measurement and runbook

## Sub-features

- `scripts/make_artillery_keys.py` writes `load-test/keys.csv` (first line `api_key`, then one key
  per line; git-ignored). `LOAD_TEST_API_KEYS` (comma-separated, blanks stripped, all used in order)
  wins over `--keys-file`; with `--keys-file` it takes non-revoked entries whose user starts with
  `loadtest`, sorted by user, the first `--count` (default 4). Too few: exit 2, no file. `--out`
  changes where it writes.
- `load-test/load-test.yml` and `load-test/load-test-containment.yml` read `prompts.csv` and
  `keys.csv` and send `X-API-Key: "{{ api_key }}"` on every request, rotating through the keys.
  Phases are unchanged (60 s x 30, 240 s x 12).
- `scripts/measure_throughput.py` reads the key only from `MEASURE_API_KEY` and sends it only as
  `X-API-Key`; without it: a message naming `MEASURE_API_KEY`, exit 2, no request sent.
- `api_keys.example.json` has 4 fake `loadtest-*` keys, each with `tokens_per_minute` 60,000,
  above the lower bound 53,760 = 30 requests in the busiest minute x (1,536 + 256).
- `docs/RUNBOOK.md`: compose start, copy key file, keys.csv, local measuring, the quota formula,
  the five status counts to record (200, 429, 503 overloaded, 504 timeout, 502 upstream), cleanup.
- Optional calibration with a real model: `tests/test_calibration_real_model.py` (skipped without
  `LLAMA_URL`).

## How to get to it (user POV)

Before a load test, Person B (or the TA) copies the key file, writes `keys.csv` from it and runs
`artillery run`. The gateway should then answer only 200 or 503, never 401 or 429, because every
load-test key has enough quota. Full steps: `docs/RUNBOOK.md`.

## Driving it

Preconditions: the packages in `requirements-dev.txt` installed (see
`docs/skills/verify-llm-architect/SKILL.md` `## Launch`). Type a literal folder for `<run>`, e.g.
`.verify-runs/run-1`. No real model and no Artillery are needed for these steps.

- Write keys from the example file into the run folder:
  `python3 scripts/make_artillery_keys.py --keys-file api_keys.example.json --out <run>/keys.csv`
  → prints `wrote 4 keys from api_keys.example.json to <run>/keys.csv`; `cat <run>/keys.csv` shows
  `api_key` and the four `loadtest-1`..`loadtest-4` placeholder keys.
- Too few keys: `python3 scripts/make_artillery_keys.py --keys-file api_keys.example.json --count 5 --out <run>/five.csv`
  → `Exit code 2`, a message saying 4 keys were found and 5 are needed; `<run>/five.csv` does not exist.
- From the environment (the user supplies their own keys): set `LOAD_TEST_API_KEYS` to
  `<key1>,<key2>` and run `python3 scripts/make_artillery_keys.py --out <run>/env.csv` → the CSV
  holds those keys in that order, even if `--keys-file` is also given.
- Measure without a key: `python3 scripts/measure_throughput.py --slots 4`
  → `Exit code 2`, a message naming `MEASURE_API_KEY`, no request sent.
- Behaviour through the real gateway and the mock (30 requests at `max_tokens` 200 and 60 at 256,
  4 keys in turn; only 200/503, every key gets a 200), the YAML payload and the quota bound:
  `python -m pytest tests/test_load_test_keys.py tests/test_measure_key.py -v` → all pass.
- Calibration without a model: `python -m pytest tests/test_calibration_real_model.py -q -rs`
  → every test `SKIPPED` with a reason naming `LLAMA_URL`, exit code 0.
- With a running stack (`docker compose up`, see `docs/RUNBOOK.md`):
  `python3 scripts/make_artillery_keys.py --keys-file api_keys.json` then
  `artillery run --target http://localhost:8000 load-test/load-test.yml` → the summary's
  `http.codes` shows only 200 and 503.

## Gotchas

- `load-test/keys.csv` and `api_keys.json` are git-ignored; never commit them or paste keys into the YAML.
- Artillery reads `keys.csv` relative to the YAML, so write it to `load-test/keys.csv` (the default)
  before `artillery run`.
- If the TA raises the traffic, recompute the quota with the formula in `docs/RUNBOOK.md`; a 429
  during a load test means the quota is too low, not that the system is full.
- AWS deployment and ALB load tests wait for the AWS meeting.

## Code

`scripts/make_artillery_keys.py`, `scripts/measure_throughput.py`, `load-test/*.yml`,
`api_keys.example.json`, `tests/test_load_test_keys.py`, `tests/test_measure_key.py`,
`tests/test_calibration_real_model.py`.
