"""Reading Person B's key file: revoked keys, extra fields, broken files."""
import json

import pytest

from app import auth, config


def load(monkeypatch, data):
    """Load a key table from an in-memory JSON value."""
    monkeypatch.setattr(config, "API_KEYS_JSON", json.dumps(data))
    return auth.load_key_table()


def test_reads_b_format_and_keeps_only_hashes(monkeypatch):
    table = load(monkeypatch, {
        "key-alice": {"user": "alice", "revoked": False},
        "key-load": {"user": "loadtest", "revoked": False, "tokens_per_minute": 60000},
    })
    assert table == {
        auth.hash_key("key-alice"): "alice",
        auth.hash_key("key-load"): "loadtest",
    }
    # The raw key itself is not stored in the table.
    assert "key-alice" not in table


def test_revoked_key_is_skipped(monkeypatch):
    table = load(monkeypatch, {
        "key-alice": {"user": "alice", "revoked": True},
        "key-bob": {"user": "bob"},  # "revoked" missing means not revoked
    })
    assert list(table.values()) == ["bob"]


@pytest.mark.parametrize("bad", [
    {"users": [{"user_id": "alice", "key_sha256": "abc"}]},  # our old format
    {"key-alice": {"name": "alice"}},                         # no "user"
    ["key-alice"],                                            # not an object
])
def test_broken_file_fails_at_startup(monkeypatch, bad):
    with pytest.raises(ValueError):
        load(monkeypatch, bad)
