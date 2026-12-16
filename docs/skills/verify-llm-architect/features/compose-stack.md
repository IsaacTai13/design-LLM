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
    `api_keys.example.json`, prints `load_key_table() entries: 6` (the non-revoked keys). A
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
  api_keys.example.json ...`; and `example key file: exit code 0; api_keys_loaded=6;
  non-revoked in example=6`. Both numbers must be equal: the first is what the gateway's own
  `/debug/config` route reports, the second is counted straight from `api_keys.example.json`,
  which holds 6 non-revoked keys (`alice`, `person-a` and the four load-test keys
  `loadtest-1`..`loadtest-4`) plus one revoked key that is not counted.
- Person A's folder unchanged: covered by `test_conversation_untouched` in the first step
  (nothing under `services/conversation/` changed or added since this branch left
  `origin/main`; it is `SKIPPED` only outside a git checkout or without `origin/main`).
- Keep the console output of the steps: wrap any step's command in
  `python3 docs/skills/verify-llm-architect/scripts/run_logged.py <run> <name> -- <command ...>`,
  e.g. `python3 docs/skills/verify-llm-architect/scripts/run_logged.py <run> driving -- python -m pytest tests/test_skeleton.py -v`.
  It prints the output as usual and appends the command, its output and `exit code N` to
  `<run>/<name>.log` (use the same `<name>`, e.g. `driving`, for every step to get one log).
  It returns the command's own exit code. A sandboxed reader puts the runner in front of
  `run_logged.py` when the wrapped command is `docker`.
- Check Docker before touching anything (creates nothing at the repository root):
  `python3 docs/skills/verify-llm-architect/scripts/docker_probe.py <run>` — saves
  `<run>/docker_probe.txt`; last line `docker usable: yes` (exit 0). A sandboxed reader puts the
  runner in front of it, alone in its call, because the Docker steps below run through the runner.
  If it prints `docker usable: no (...)` (`Exit code 1`: no `docker` program, `~/.docker` not
  writable, or no daemon), stop here and skip every step below; in particular do not
  copy the key file. The steps above already prove the wiring and the key count with the same
  gateway code and compose's own environment, but the real containers are not observed, so write
  "Docker steps not run: <reason from docker_probe.txt>" in your evidence instead of claiming
  they passed.
- Copy the key file (only after `docker usable: yes`): first `ls api_keys.json`. If it exists,
  keep it (it holds someone's real keys) and skip the copy. If `ls` says it does not exist, copy
  the example and remember that you created it:
  `python3 -c "import shutil; shutil.copyfile('api_keys.example.json', 'api_keys.json')"`
- Start (Docker, detached so the next step can run):
  `python3 docs/skills/verify-llm-architect/scripts/run_logged.py <run> docker -- docker compose up --build -d`
  — all containers except `inference` (profile `full`) start; `<run>/docker.log` keeps the output.
- Check the key count in the running gateway:
  `python3 docs/skills/verify-llm-architect/scripts/run_logged.py <run> docker -- curl -s http://127.0.0.1:8000/debug/config`
  — shows `api_keys_loaded` equal to the number of non-revoked keys in `api_keys.json` (6 for an
  unchanged copy of the example).
- Stop: `python3 docs/skills/verify-llm-architect/scripts/run_logged.py <run> docker -- docker compose down`.
- Cleanup: remove `api_keys.json` only if you created it in the copy step above (it is then just
  the example's placeholder keys): `python3 -c "import os; os.remove('api_keys.json')"`. If it
  was there before you started, leave it; if Docker was not usable you never copied it, so there
  is nothing to remove. It is git-ignored either way, so it is never committed. Keep `<run>`.

## Gotchas

- `docker compose up` without `api_keys.json` fails with a "bind source path does not exist"
  error: copy `api_keys.example.json` first.
- `services/conversation/docker-compose.yml` is Person A's own file (db only, run from that
  folder); the root file repeats its `db` settings with paths from the root.
- The example keys are placeholders: replace them before anyone else can reach port 8000/8001.

## Code

- `docker-compose.yml` (root), `KeyStore.from_file` in `services/gateway/main.py`,
  `tests/test_compose.py`, `docs/skills/verify-llm-architect/scripts/compose_check.py`.
