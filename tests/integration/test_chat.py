from httpx import AsyncClient

API = "/api/v1/chat"


async def _enable(client: AsyncClient, headers: dict[str, str]) -> str:
    response = await client.put(
        f"{API}/settings",
        json={
            "enabled": True,
            "title": "Toko Jaya",
            "greeting": "Halo!",
            "language": "id",
            "allowed_domains": ["https://Example.com/", "localhost:5500"],
        },
        headers=headers,
    )
    assert response.status_code == 200, response.text
    assert response.json()["allowed_domains"] == ["example.com", "localhost:5500"]
    return response.json()["site_key"]


async def test_only_the_owner_configures_and_domains_cannot_break_the_header(
    client: AsyncClient, super_admin_headers: dict[str, str], admin_headers: dict[str, str]
) -> None:
    body = {"enabled": True, "title": "T", "greeting": "Hi", "allowed_domains": []}
    assert (
        await client.put(f"{API}/settings", json=body, headers=admin_headers)
    ).status_code == 403
    body["allowed_domains"] = ["evil.com; script-src *"]
    assert (
        await client.put(f"{API}/settings", json=body, headers=super_admin_headers)
    ).status_code == 422
    key = (await client.get(f"{API}/settings", headers=admin_headers)).json()["site_key"]
    assert (await client.get(f"{API}/public/{key}")).status_code == 404  # still off


async def test_visitor_and_team_talk(
    client: AsyncClient,
    super_admin_headers: dict[str, str],
    admin_headers: dict[str, str],
    member_headers: dict[str, str],
) -> None:
    site = f"{API}/public/{await _enable(client, super_admin_headers)}"
    started = await client.post(
        f"{site}/conversations",
        json={"name": "Jane Doe", "email": "Jane@Example.com", "message": "Halo"},
    )
    assert started.status_code == 201, started.text
    visitor = {"X-Chat-Token": started.json()["token"]}
    assert (
        await client.get(f"{site}/messages", headers={"X-Chat-Token": "guess"})
    ).status_code == 404

    [chat] = (await client.get(f"{API}/conversations", headers=member_headers)).json()
    assert (chat["unread"], chat["assignee_id"], chat["visitor_email"]) == (
        1,
        None,
        "jane@example.com",
    )
    one = f"{API}/conversations/{chat['id']}"
    # The super admin may answer without taking the chat, but saves no contacts.
    helped = await client.post(
        f"{one}/messages", json={"message": "Sebentar ya"}, headers=super_admin_headers
    )
    assert (helped.status_code, helped.json()["assignee_id"]) == (200, None)
    refused = await client.post(f"{one}/contact", headers=super_admin_headers)
    assert refused.status_code == 403

    # A note takes nothing and never reaches the visitor; a reply takes the chat.
    await client.post(
        f"{one}/messages", json={"message": "VIP", "note": True}, headers=admin_headers
    )
    replied = await client.post(
        f"{one}/messages", json={"message": "Hai Jane"}, headers=admin_headers
    )
    assert replied.json()["assignee_id"] is not None
    thread = (await client.get(f"{site}/messages", headers=visitor)).json()["messages"]
    assert [m["body"] for m in thread] == ["Halo", "Sebentar ya", "Hai Jane"]
    assert (await client.get(f"{API}/conversations", headers=member_headers)).json() == []
    assert (await client.get(one, headers=member_headers)).status_code == 404

    saved = await client.post(f"{one}/contact", headers=admin_headers)
    contact = await client.get(
        f"/api/v1/contacts/{saved.json()['contact_id']}", headers=admin_headers
    )
    assert (contact.json()["first_name"], contact.json()["last_name"]) == ("Jane", "Doe")

    await client.patch(one, json={"status": "closed"}, headers=admin_headers)
    await client.post(f"{site}/messages", json={"message": "One more"}, headers=visitor)
    again = (await client.get(one, headers=admin_headers)).json()
    assert (again["status"], again["unread"]) == ("open", 1)
    released = await client.patch(one, json={"assignee_id": None}, headers=admin_headers)
    assert (released.json()["assignee_id"], released.json()["contact_id"]) == (None, None)


async def test_one_address_cannot_flood_new_chats(
    client: AsyncClient, super_admin_headers: dict[str, str]
) -> None:
    url = f"{API}/public/{await _enable(client, super_admin_headers)}/conversations"
    body = {"name": "Bot", "message": "spam"}
    codes = [(await client.post(url, json=body)).status_code for _ in range(11)]
    assert codes == [201] * 10 + [429]
