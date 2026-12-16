"""Test setup: a clean test database + the fake gateway, wired together in memory.

Needs PostgreSQL running:  docker compose up -d db
The tests use the separate database "conversations_test", so they never
touch your real chats.
"""
import json
import os

from tests.helpers import KEYS

# These must be set BEFORE importing the app, because app/config.py reads
# them once at import time.
# Person B's key file format: {"<raw key>": {"user": ..., "revoked": ...}}
os.environ["API_KEYS_JSON"] = json.dumps({
    key: {"user": user, "revoked": False} for user, key in KEYS.items()
})
os.environ.setdefault("DATABASE_URL", "postgresql://conv:conv@127.0.0.1:5433/conversations_test")

import httpx  # noqa: E402
import pytest  # noqa: E402

from app import auth, db, main  # noqa: E402
from app.gateway_client import GatewayClient  # noqa: E402
from fake_gateway import main as fake  # noqa: E402


@pytest.fixture
async def client():
    """An HTTP client that talks to our app, which talks to the fake gateway.

    Nothing goes over the network: httpx calls both apps directly in memory.
    """
    pool = await db.create_pool(os.environ["DATABASE_URL"])
    await pool.execute("TRUNCATE messages, conversations")  # start empty every test

    fake.reset_state()
    fake.STATE["delay"] = 0  # no waiting between words in tests
    fake_http = httpx.AsyncClient(
        # raise_app_exceptions=False: when the fake "crashes" mid-answer (#cut),
        # we want to see a broken stream, like in real life, not a Python error.
        transport=httpx.ASGITransport(app=fake.app, raise_app_exceptions=False),
        base_url="http://fake-gateway",
    )

    # Normally the app's startup code fills these in. Tests do it by hand.
    main.app.state.pool = pool
    main.app.state.key_table = auth.load_key_table()
    main.app.state.gateway = GatewayClient("http://fake-gateway", http=fake_http)

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=main.app), base_url="http://test"
    ) as c:
        yield c

    await fake_http.aclose()
    await pool.close()


@pytest.fixture
def gateway_state():
    """What the fake gateway saw (last request, counts)."""
    return fake.STATE
