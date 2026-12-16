# Whole stack with docker compose (gateway + conversation + db)

## Sub-features

- `docker compose up` at the repository root starts exactly four services: `gateway` (8000),
  `conversation` (Person A, 8001), `db` (PostgreSQL 16, host port 5433) and `inference`
  (only with `--profile full`; unchanged from the teacher's file).
- One key file for both services: `gateway` and `conversation` both get
  `API_KEYS_FILE=/run/keys/api_keys.json` and mount `./api_keys.json` there read-only. The
  conversation service gets no inline keys (`API_KEYS_JSON` is not set).
- `conversation` reaches the gateway at `http://gateway:8000` and the database at host `db`.
- `db` keeps data in the named volume `conversation-data` and runs
  `services/conversation/docker/initdb` once on first start.
- If `./api_keys.json` is missing, compose refuses to start instead of creating an empty folder
  (`bind.create_host_path: false`).
- If the gateway's `API_KEYS_FILE` points at a missing file or a folder, the gateway stops at
  startup with an error that names the path and tells you to copy `api_keys.example.json`;
  no key value is printed.
- The gateway stays one container with one worker (quota and queue live in its memory).

## How to get to it (user POV)

Person A or Person B copies `api_keys.example.json` to `api_keys.json`, fills in real keys, runs
`docker compose up --build`, and talks to the conversation service on port 8001, which forwards
each user's own `X-API-Key` to the gateway on port 8000.

## Driving it

Preconditions: packages from `requirements-dev.txt` installed (see
`docs/skills/verify-llm-architect/SKILL.md` `## Launch`). This page does not need Launch's
`smoke.py` run first: `smoke.py` checks the gateway alone, not the compose file; every step below
starts what it needs itself. Docker is needed only for the last three steps; everything before
them proves the wiring without Docker. Type a literal folder for `<run>` (e.g. `.verify-runs/run-1`).

- Wiring tests without Docker:
  `python -m pytest tests/test_compose.py -v -s --junitxml=<run>/test_compose.xml`
  — 10 tests, all `PASSED`:
  - `test_compose_services_and_inference_original`: services are exactly gateway, inference,
    conversation, db; the inference block equals the teacher's; `services/conversation/README.md` exists.
  - `test_gateway_stays_one_replica_without_inline_keys`: gateway build `./services/gateway`,
    ports `8000:8000`, no deploy/replicas/scale, no `--workers`; no `GATEWAY_API_KEY` in the file.
  - `test_api_keys_file_both_services`: gateway and conversation both have
    `API_KEYS_FILE=/run/keys/api_keys.json` and mount `./api_keys.json` there read-only, long
    syntax, `create_host_path: false`; no short-syntax `api_keys.json` mount.
  - `test_conversation_env`: no `API_KEYS_JSON` and no `GATEWAY_API_KEY`;
    `GATEWAY_URL=http://gateway:8000`; `DATABASE_URL` host is `db`.
  - `test_db_paths_from_root`: db mounts
    `./services/conversation/docker/initdb:/docker-entrypoint-initdb.d:ro` and the named volume
    `conversation-data` (declared at top level), and the initdb folder exists from the root.
  - `test_example_keys_are_fake`: every example key is a `replace-me` placeholder with a string
    `user` and a boolean `revoked`.
  - `test_conversation_loads_key_file`: Person A's key loader, run in a separate process with
    compose's conversation environment and `API_KEYS_FILE` pointing at a copy of
    `api_keys.example.json`, prints `load_key_table() entries: 3` (the non-revoked keys). A
    missing package fails the test and names the package.
  - `test_missing_key_file_message`: the gateway exits non-zero for a missing path and for a
    folder; the printed `KeyFileError` line names the path and `api_keys.example.json` and
    contains no key; with a real key file it starts.
  - `test_compose_smoke_with_mock`: the gateway started with compose's own gateway environment
    (`API_KEYS_FILE` swapped for a copy of `api_keys.example.json`, `INFERENCE_URL` for the mock
    llama-server) answers `POST /v1/chat` with 200 for a non-revoked example key, and 401
    `{"error":"invalid_api_key"}` without `X-API-Key` and with the revoked key.
  - `test_conversation_untouched`: see the last step without Docker below.
- Project skeleton tests: `python -m pytest tests/test_skeleton.py -v` — all pass except
  `test_manifest_matches_source`, which is `SKIPPED` when the teacher's folder
  `_brief/W12/capstone-llm-serving` is not in the checkout (teammates never have it). The two
  compose tests here pass: `test_compose_matches_original` (four services, inference unchanged,
  gateway build and ports unchanged) and `test_conversation_placeholder` (conversation build
  `./services/conversation`, ports `8001:8001`).
- Text evidence without Docker: `python3 docs/skills/verify-llm-architect/scripts/compose_check.py <run>`
  — prints and saves `<run>/compose_check.txt`: `services: conversation, db, gateway, inference`;
  each service's environment and volumes; the `MODIFIED_FILES` reasons (docker-compose.yml names
  conversation, db and `API_KEYS_FILE`; main.py names the missing-key-file error); `missing key
  file: exit code 1; main.KeyFileError: API_KEYS_FILE=<path> does not exist: copy
  api_keys.example.json ...`; and `example key file: exit code 0; api_keys_loaded=3;
  non-revoked in example=3` (the number `/debug/config` reports, read from the gateway's own
  `/debug/config` route).
- Person A's folder unchanged: covered by `test_conversation_untouched` in the first step
  (nothing under `services/conversation/` changed or added since this branch left
  `origin/main`; it is `SKIPPED` only outside a git checkout or without `origin/main`).
- Copy the key file (Docker steps; only if `api_keys.json` does not exist yet):
  `python3 -c "import shutil; shutil.copyfile('api_keys.example.json', 'api_keys.json')"`
- Start (Docker, runs in the foreground): `docker compose up --build` — all containers except
  `inference` (profile `full`) start; `curl -s http://127.0.0.1:8000/debug/config` shows
  `api_keys_loaded` equal to the number of non-revoked keys in `api_keys.json`. Where Docker
  cannot run (no daemon, or a sandbox that blocks `~/.docker`), the `compose_check.py` step
  above is the substitute for this number.
- Stop: `docker compose down`.

## Gotchas

- `docker compose up` without `api_keys.json` fails with a "bind source path does not exist"
  error: copy `api_keys.example.json` first.
- `services/conversation/docker-compose.yml` is Person A's own file (db only, run from that
  folder); the root file repeats its `db` settings with paths from the root.
- The example keys are placeholders: replace them before anyone else can reach port 8000/8001.

## Code

- `docker-compose.yml` (root), `KeyStore.from_file` in `services/gateway/main.py`,
  `tests/test_compose.py`, `docs/skills/verify-llm-architect/scripts/compose_check.py`.
