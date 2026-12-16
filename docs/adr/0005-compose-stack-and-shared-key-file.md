# 0005 One compose file for the whole stack, one read-only key file

## Status
Accepted

## Context
Person A's conversation service and its PostgreSQL database were only runnable from their own
folder (`services/conversation/docker-compose.yml`), so the root `docker-compose.yml` could not
start the whole system. Both the gateway and the conversation service must accept exactly the
same API keys (the conversation service checks the key, then forwards the same key to the
gateway), and the keys must never be written into the compose file or committed. The gateway
must stay one container with one worker because quota and queue live in its memory.

## Decision
- The root `docker-compose.yml` has exactly four services: `gateway`, `inference` (unchanged from
  the teacher), `conversation` (`./services/conversation`, port 8001) and `db` (same settings as
  Person A's own file, paths counted from the root, named volume `conversation-data`).
- `gateway` and `conversation` both set `API_KEYS_FILE=/run/keys/api_keys.json` and mount the
  git-ignored `./api_keys.json` there with the long volume syntax, `read_only: true` and
  `bind.create_host_path: false`. The conversation service gets no `API_KEYS_JSON`.
- `KeyStore.from_file` raises `KeyFileError` at startup when `API_KEYS_FILE` is set but is
  missing or a folder; the message names the path and says to copy `api_keys.example.json`, and
  never contains a key.

```mermaid
flowchart LR
  F[./api_keys.json] -- ro mount --> G[gateway /run/keys/api_keys.json]
  F -- ro mount --> C[conversation /run/keys/api_keys.json]
  C -- X-API-Key --> G
  C --> D[(db)]
```

## Alternatives
- Short syntax `./api_keys.json:/run/keys/api_keys.json:ro`: Docker silently creates an empty
  folder when the file is missing, and the services then fail with a confusing error.
- Keys inline in `API_KEYS_JSON` for the conversation service: keys would end up in the compose
  file or shell history, and two copies could drift apart.
- Including Person A's compose file: its relative paths point inside its own folder, and
  that folder is Person A's to change.

## Consequences
- `docker compose up` refuses to start until someone copies `api_keys.example.json` to
  `api_keys.json`; the skill and the compose header say so.
- The `db` settings exist twice (root file and Person A's file); a change to one must be copied.
- Tests check the wiring by reading the YAML and run Person A's key loader only in a subprocess,
  so no Docker is needed.
