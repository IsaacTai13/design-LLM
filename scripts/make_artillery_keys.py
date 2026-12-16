"""Write load-test/keys.csv, the X-API-Key list the Artillery YAML files rotate through.

Sources, in order:
  1. LOAD_TEST_API_KEYS: comma-separated keys, blanks stripped, all used in the given order.
  2. --keys-file <ApiKeyFile>: non-revoked entries whose user starts with 'loadtest',
     sorted by user, the first --count (default 4).

Fewer than --count usable keys in --keys-file -> exit 2, and no file is written.
The keys are never printed.

Usage:
  LOAD_TEST_API_KEYS=key1,key2,key3,key4 python3 scripts/make_artillery_keys.py
  python3 scripts/make_artillery_keys.py --keys-file api_keys.json [--count 4] [--out load-test/keys.csv]
"""
import argparse
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OUT = ROOT / "load-test" / "keys.csv"
HEADER = "api_key"
USER_PREFIX = "loadtest"


class KeySourceError(Exception):
    """Not enough usable keys; the message never contains a key."""


def keys_from_env(value):
    return [part.strip() for part in value.split(",") if part.strip()]


def keys_from_file(path, count):
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise KeySourceError("cannot read key file {}: {}".format(path, type(exc).__name__)) from exc
    if not isinstance(data, dict):
        raise KeySourceError("key file {} is not a JSON object".format(path))
    usable = []
    for raw, entry in data.items():
        if not isinstance(entry, dict):
            continue
        user = entry.get("user")
        if isinstance(user, str) and user.startswith(USER_PREFIX) and entry.get("revoked") is False:
            usable.append((user, raw))
    usable.sort()
    if len(usable) < count:
        raise KeySourceError(
            "key file {} has {} non-revoked keys whose user starts with '{}', need {}; "
            "add more or set LOAD_TEST_API_KEYS".format(path, len(usable), USER_PREFIX, count))
    return [raw for _, raw in usable[:count]]


def write_csv(out, keys):
    """Write to a temporary file next to out, then rename, so no partial file is ever left."""
    out = Path(out)
    out.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".keys-", suffix=".csv", dir=str(out.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as fh:
            fh.write(HEADER + "\n")
            for key in keys:
                fh.write(key + "\n")
        os.replace(tmp, str(out))
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--keys-file", help="ApiKeyFile to take the loadtest* keys from")
    parser.add_argument("--count", type=int, default=4, help="how many keys to take from --keys-file")
    parser.add_argument("--out", default=str(DEFAULT_OUT), help="where to write the CSV")
    args = parser.parse_args(argv)

    env_value = os.environ.get("LOAD_TEST_API_KEYS", "")
    try:
        if env_value.strip():
            keys = keys_from_env(env_value)
            source = "LOAD_TEST_API_KEYS"
        elif args.keys_file:
            keys = keys_from_file(args.keys_file, args.count)
            source = args.keys_file
        else:
            raise KeySourceError("set LOAD_TEST_API_KEYS or pass --keys-file")
    except KeySourceError as exc:
        print("make_artillery_keys: " + str(exc), file=sys.stderr)
        return 2
    write_csv(args.out, keys)
    print("wrote {} keys from {} to {}".format(len(keys), source, args.out))
    return 0


if __name__ == "__main__":
    sys.exit(main())
