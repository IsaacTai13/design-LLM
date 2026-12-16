# 0007 Load-test keys: a generated keys.csv, four `loadtest*` keys, quota from a formula

## Status
Accepted

## Context
Since the gateway checks `X-API-Key` and a per-key token quota, the teacher's Artillery YAML
files and `scripts/measure_throughput.py` (which sent no key) would only get 401. The TA runs
the load test live, so the keys must be easy to supply, must never be committed (not in YAML,
not in a CSV in git), and the load-test keys must not hit 429: a load test measures whether the
whole system is full (503), and a per-key 429 would hide that.

## Decision
- `scripts/make_artillery_keys.py` is the only writer of `load-test/keys.csv` (header `api_key`,
  git-ignored). `LOAD_TEST_API_KEYS` (comma-separated) wins; otherwise `--keys-file` takes the
  non-revoked entries whose `user` starts with `loadtest`, sorted by user, first `--count`
  (default 4). Too few keys: exit 2, written via a temporary file and rename so no partial CSV
  is left.
- Both YAML files list two payloads (`prompts.csv`, `keys.csv` with `skipHeader: true`) and send
  `X-API-Key: "{{ api_key }}"`; phases are unchanged.
- `measure_throughput.py` reads only `MEASURE_API_KEY`, sends it only as a header, exits 2
  without it.
- Quota bound per load-test key: `ceil(busiest-minute requests / keys) × (1,536 + max_tokens)`.
  `api_keys.example.json` carries 4 fake `loadtest-*` keys at 60,000 tokens/min, above the
  worst case of all 30 requests of `load-test.yml` on one key at `max_tokens` 256 (53,760).
  Tests compute the bound from the YAML and the `Settings` defaults instead of hard-coding it.

```mermaid
flowchart LR
  F[api_keys.json] -->|--keys-file| M[make_artillery_keys.py]
  E[LOAD_TEST_API_KEYS] -->|wins| M
  M --> C[load-test/keys.csv]
  C --> A[artillery run] -->|X-API-Key| G[gateway]
  K[MEASURE_API_KEY] --> T[measure_throughput.py] -->|X-API-Key| G
```

## Alternatives
- Keys written straight into the YAML or an environment variable expanded by Artillery: keys
  would end up in git or depend on Artillery's templating of env vars per request; rejected.
- One shared load-test key with a huge quota: works, but rotating 4 keys also exercises the
  per-key ledger the way 4 real users would.

## Consequences
- Someone must run the script before `artillery run`; the runbook (`docs/RUNBOOK.md`) puts it
  as a step. The example file now has 6 non-revoked keys instead of 3.
- If the TA raises the traffic beyond the bound, `tokens_per_minute` must be raised by hand; the
  runbook shows the recalculation.
