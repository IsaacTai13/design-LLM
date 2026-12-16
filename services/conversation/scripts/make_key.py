"""Create test API keys in Person B's key file format.

Usage (run from the services/conversation folder):
    python scripts/make_key.py alice bob

What it does:
  - Makes a new random key for each user name you give.
  - Prints each key so you can type it into the chat page.
  - Saves the keys into config/api_keys.json, in the format the gateway
    (Person B) also reads:
        {"<raw key>": {"user": "alice", "revoked": false}}
  - Running it again for the same user replaces that user's old key.

config/api_keys.json holds real keys, so it is git-ignored. Never commit it,
never paste it into chat, never put it in a URL (spec section 2).
For the real demo, Person B hands out the shared key file instead.
"""
import json
import os
import secrets
import sys

KEYS_FILE = os.path.join("config", "api_keys.json")


def main():
    names = sys.argv[1:]
    if not names:
        print("Usage: python scripts/make_key.py <user_id> [<user_id> ...]")
        sys.exit(1)

    # Load the existing file, or start an empty one.
    if os.path.exists(KEYS_FILE):
        with open(KEYS_FILE, encoding="utf-8") as f:
            data = json.load(f)
    else:
        data = {}

    for user_id in names:
        # 32 random bytes, written as URL-safe text. Impossible to guess.
        key = "dc-" + secrets.token_urlsafe(32)

        # Remove this user's old key (if any), then add the new one.
        data = {k: v for k, v in data.items() if v.get("user") != user_id}
        data[key] = {"user": user_id, "revoked": False}

        print("{:<10} {}".format(user_id, key))

    os.makedirs("config", exist_ok=True)
    with open(KEYS_FILE, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    print("\nSaved to {} (git-ignored).".format(KEYS_FILE))


if __name__ == "__main__":
    main()
