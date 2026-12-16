"""Who is calling? Turn the X-API-Key header into a user_id.

Spec section 2:
  - Every test user has their own API key, sent as the header X-API-Key.
  - We (A) check the key first, then pass the SAME key on to B.
  - B checks it again on its side and counts quota for that user.
  - Any "user_id" field in a request body is ignored. Only the key decides.

The key file is Person B's file (spec section 6: B hands out the test keys),
so we read B's format. That file holds raw keys, but as soon as we load it we
keep only the SHA-256 hash of each key in memory. The raw keys are not kept
in our lookup table and never written to logs.
"""
import hashlib
import json
from dataclasses import dataclass
from typing import Dict

from fastapi import Header, Request

from . import config
from .errors import ApiError


def hash_key(api_key: str) -> str:
    """The same key always gives the same 64-character hash."""
    return hashlib.sha256(api_key.encode("utf-8")).hexdigest()


def load_key_table() -> Dict[str, str]:
    """Read Person B's key file and return {key_hash: user_id}.

    Format (the same file the gateway reads, see docs/ARCHITECTURE.md in the repo):
        {
          "<raw key>": {"user": "alice", "revoked": false},
          "<raw key>": {"user": "loadtest", "revoked": false, "tokens_per_minute": 60000}
        }
    - "revoked": true  -> the key is skipped, so it gets 401 (spec: keys are
      revoked after the demo).
    - "tokens_per_minute" is B's quota setting; we do not need it.
    A broken file stops the service at startup (ValueError), instead of
    failing later on every request.
    """
    if config.API_KEYS_JSON:
        raw = json.loads(config.API_KEYS_JSON)
    else:
        with open(config.API_KEYS_FILE, encoding="utf-8") as f:
            raw = json.load(f)

    if not isinstance(raw, dict):
        raise ValueError("key file must be a JSON object: {\"<key>\": {\"user\": ...}}")

    table = {}
    for key, entry in raw.items():
        if not isinstance(entry, dict) or not isinstance(entry.get("user"), str):
            # Do not put the key itself in the error message.
            raise ValueError("every key file entry needs a \"user\" string")
        if entry.get("revoked", False):
            continue
        table[hash_key(key)] = entry["user"]
    return table


@dataclass
class CurrentUser:
    user_id: str
    api_key: str  # kept only so we can forward it to B; never logged


async def current_user(request: Request, x_api_key: str = Header(default="")) -> CurrentUser:
    """FastAPI "dependency": every route that lists it gets a checked user.

    If the key is missing or unknown, the route never runs and the
    browser gets 401 {"error": "invalid_api_key"}.
    """
    key_table = request.app.state.key_table
    # We look up by hash, so we never compare raw keys character by character.
    user_id = key_table.get(hash_key(x_api_key)) if x_api_key else None
    if user_id is None:
        raise ApiError(401, "invalid_api_key")
    return CurrentUser(user_id=user_id, api_key=x_api_key)
