"""Small helpers shared by the tests."""
import json

# Test-only keys. Not real secrets: they only work against the test setup.
KEYS = {"alice": "test-key-alice", "bob": "test-key-bob"}


def as_user(name: str) -> dict:
    """Headers that make a request come from this test user."""
    return {"X-API-Key": KEYS[name]}


def parse_sse(text: str) -> list:
    """Turn a Server-Sent Events body into a list of event dicts."""
    events = []
    for chunk in text.split("\n\n"):
        for line in chunk.split("\n"):
            if line.startswith("data:"):
                events.append(json.loads(line[5:]))
    return events


async def new_conversation(client, user: str) -> str:
    res = await client.post("/api/conversations", json={}, headers=as_user(user))
    assert res.status_code == 201
    return res.json()["id"]


async def ask(client, user: str, conversation_id: str, text: str, client_msg_id=None) -> list:
    """Send a question and return all streamed events."""
    body = {"content": text}
    if client_msg_id:
        body["client_msg_id"] = client_msg_id
    res = await client.post(
        "/api/conversations/{}/messages".format(conversation_id), json=body, headers=as_user(user)
    )
    assert res.status_code == 200, res.text
    return parse_sse(res.text)


async def messages_of(client, user: str, conversation_id: str) -> list:
    res = await client.get("/api/conversations/{}/messages".format(conversation_id), headers=as_user(user))
    assert res.status_code == 200
    return res.json()
