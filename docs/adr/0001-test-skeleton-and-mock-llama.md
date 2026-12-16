# 0001 Test skeleton: copied teacher files, SHA-256 manifest, threaded mock llama-server

## Status
Accepted

## Context
The gateway must be tested without a real model, by teammates who do not have the
teacher's `_brief/` folder. The teacher's files must stay provably unchanged unless an
edit is listed, and later tests need an upstream they can hold, release and disconnect.

## Decision
- The 22 teacher files are copied byte-identical; `tests/fixtures/w12_manifest.json`
  stores only their SHA-256 (not copies). Edits are listed in `MODIFIED_FILES` in
  `tests/test_skeleton.py` (`cdk/cdk.json` bucket placeholder, `docker-compose.yml` comments).
- `tests/mock_llama` is a stdlib `ThreadingHTTPServer` on a free port: one thread per
  connection, so held requests can block on a `threading.Condition` (`MockControl`) and a
  disconnect is seen by peeking the socket while held.
- The gateway runs under uvicorn in a thread (`tests/gateway_server.py`), loaded fresh from
  `services/gateway/main.py` after env vars are set, because main.py reads env at import.
- The shared fixtures (`mock_llama`, `api_keys`, `gateway`, `client`) live in
  `tests/fixtures_plugin.py`. Test modules that use them declare
  `pytest_plugins = ["tests.fixtures_plugin"]`, and `tests/conftest.py` re-exports them for
  any other test. This keeps the tests runnable when pytest is started with `--noconftest`
  (as some CI harnesses do), at the cost of one extra line per test module.

## Consequences
Real TCP between client, gateway and mock, so disconnects behave as in production.
The mock is not uvicorn as first sketched in the architecture; its interface is the same.

## Alternatives considered
- uvicorn/Starlette mock: holding a request needs async waiting tied to a thread-safe
  control object, and disconnect detection is less direct.
- In-process `ASGITransport`: would not show real client disconnects.
