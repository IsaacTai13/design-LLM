"""Who can see what (spec section 2 and A1)."""
from tests.helpers import as_user, ask, new_conversation


async def test_missing_or_wrong_key_is_401(client):
    assert (await client.get("/api/me")).status_code == 401
    res = await client.get("/api/me", headers={"X-API-Key": "not-a-real-key"})
    assert res.status_code == 401
    assert res.json()["error"] == "invalid_api_key"


async def test_key_maps_to_user(client):
    res = await client.get("/api/me", headers=as_user("alice"))
    assert res.json() == {"user_id": "alice"}


async def test_bob_cannot_touch_alices_conversation(client):
    conv = await new_conversation(client, "alice")
    await ask(client, "alice", conv, "My secret is pineapple.")
    path = "/api/conversations/{}".format(conv)

    # Bob knows the id but gets "not found" for read, write, and delete.
    assert (await client.get(path + "/messages", headers=as_user("bob"))).status_code == 404
    res = await client.post(path + "/messages", json={"content": "hi"}, headers=as_user("bob"))
    assert res.status_code == 404
    assert (await client.delete(path, headers=as_user("bob"))).status_code == 404

    # Bob's list does not show it; Alice still has it with its messages.
    assert (await client.get("/api/conversations", headers=as_user("bob"))).json() == []
    res = await client.get(path + "/messages", headers=as_user("alice"))
    assert res.status_code == 200 and len(res.json()) == 2


async def test_alice_can_delete_her_own(client):
    conv = await new_conversation(client, "alice")
    path = "/api/conversations/{}".format(conv)
    assert (await client.delete(path, headers=as_user("alice"))).status_code == 204
    assert (await client.get(path + "/messages", headers=as_user("alice"))).status_code == 404


async def test_key_is_forwarded_and_no_ids_are_sent_to_b(client, gateway_state):
    conv = await new_conversation(client, "alice")
    await ask(client, "alice", conv, "hello")
    sent = gateway_state["last_request"]
    # The fake gateway found the user from the forwarded key.
    assert sent["user_id"] == "alice"
    # Spec: the body has only these fields. No user_id, no conversation_id.
    assert set(sent["body"].keys()) == {"messages", "max_tokens", "stream"}
    assert sent["body"]["max_tokens"] == 256
