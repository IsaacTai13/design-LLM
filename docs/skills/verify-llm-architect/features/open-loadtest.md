# Open load test (no X-API-Key)

## Sub-features

- `OPEN_LOADTEST=true` makes the gateway serve a request that has **no `X-API-Key` header at all**
  as the user `open-loadtest`. Its quota is `OPEN_LOADTEST_TOKENS_PER_MIN` (default 53,760, the
  same as the `ta` key in `api_keys.example.json`).
- A wrong key, a revoked key and an empty header value are still 401 `invalid_api_key`.
- A body `user_id` is ignored, as everywhere.
- Off by default locally; on by default in the cloud stack (`cdk/stack.py`).
- `GET /debug/config` has `open_loadtest` (true or false) and never a key.
- `load-test/classroom/load-test-containment.yml` is the teacher's class file: no key, no `keys.csv`.

## How to get to it (user POV)

A TA runs the class's Artillery file against the gateway without a key. With the switch on they get
real results (200, or 503 when busy), not a wall of 401.

## Driving it

Preconditions: the packages in `requirements-dev.txt` installed.

- Start the mock and the gateway as in `SKILL.md` `## Launch`, with `OPEN_LOADTEST=true` set.
- `curl -s -o /dev/null -w "%{http_code}\n" -X POST http://127.0.0.1:<port>/v1/chat -H "Content-Type: application/json" -d '{"messages":[{"role":"user","content":"hi"}],"max_tokens":16}'`
  → `200`. With `-H "X-API-Key: wrong"` → `401`; with `-H "X-API-Key:"` (empty) → `401`.
- Without `OPEN_LOADTEST` the first command gives `401`.
- `curl http://127.0.0.1:<port>/debug/config` → JSON with `"open_loadtest": true`.
