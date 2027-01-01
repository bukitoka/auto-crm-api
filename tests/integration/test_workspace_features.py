from datetime import timedelta
from typing import Any
from urllib.parse import parse_qs, urlparse

import httpx
import pytest
from httpx import AsyncClient
from sqlalchemy import select, text

from app.core.config import settings
from app.core.database import SessionFactory, engine
from app.core.email import Mail
from app.core.events import Event
from app.modules.dashboard import reminders
from app.modules.webhooks import delivery
from app.modules.workspace_sync import router as sync
from app.modules.workspace_sync import scheduled
from app.modules.workspace_sync.models import SyncConnection
from app.modules.workspace_sync.providers import ExternalEvent, ExternalMail
from app.shared.utils import today_utc, utc_now
from tests.fakes import FakeStorage

API = "/api/v1"


async def test_private_document_and_contact_merge(
    client: AsyncClient,
    admin_headers: dict[str, str],
    member_headers: dict[str, str],
    storage: FakeStorage,
) -> None:
    async def contact(data: dict, headers: dict[str, str]) -> str:
        response = await client.post(f"{API}/contacts", json=data, headers=headers)
        assert response.status_code == 201, response.text
        return response.json()["id"]

    keep = await contact({"first_name": "Jane", "last_name": "Lee"}, admin_headers)
    source = await contact(
        {"first_name": "jane", "last_name": "Lee", "email": "jane@example.com"}, admin_headers
    )
    other = await contact({"first_name": "Jane", "last_name": "Lee"}, member_headers)
    matches = await client.get(f"{API}/duplicates/contact/{keep}", headers=admin_headers)
    assert [row["id"] for row in matches.json()["candidates"]] == [source]

    files = {"file": ("contract.txt", b"Renewal terms", "text/plain")}
    denied = await client.post(
        f"{API}/documents", files=files, data={"contact_id": other}, headers=admin_headers
    )
    assert denied.status_code == 404
    uploaded = await client.post(
        f"{API}/documents",
        files=files,
        data={"contact_id": source, "notes": "Annual renewal"},
        headers=admin_headers,
    )
    assert uploaded.status_code == 201, uploaded.text
    document = uploaded.json()
    assert document["contact_id"] == source
    assert "object_key" not in document
    path = f"{API}/documents/{document['id']}"
    assert (await client.get(f"{path}/download", headers=member_headers)).status_code == 404
    assert (await client.get(f"{path}/download", headers=admin_headers)).status_code == 200
    assert (await client.get(f"{API}/documents", headers=member_headers)).json() == []
    assert (
        await client.get(f"{API}/documents", params={"search": "annual"}, headers=admin_headers)
    ).json() == [document]
    assert (
        await client.get(f"{API}/documents", params={"contact_id": keep}, headers=admin_headers)
    ).json() == []

    task = await client.post(
        f"{API}/tasks", json={"title": "Read contract", "contact_id": source}, headers=admin_headers
    )
    assert task.status_code == 201, task.text
    begins = utc_now() + timedelta(days=1)
    event = await client.post(
        f"{API}/calendar/events",
        json={
            "title": "Contract review",
            "contact_id": source,
            "starts_at": begins.isoformat(),
            "ends_at": (begins + timedelta(hours=1)).isoformat(),
        },
        headers=admin_headers,
    )
    assert event.status_code == 201, event.text
    activity = await client.post(
        f"{API}/activities",
        json={"type": "call", "subject": "Contract call", "contact_id": source},
        headers=admin_headers,
    )
    assert activity.status_code == 201, activity.text
    merge = await client.post(
        f"{API}/duplicates/contact/merge",
        json={"keep_id": keep, "duplicate_id": source},
        headers=admin_headers,
    )
    assert merge.status_code == 200, merge.text
    assert (await client.get(f"{API}/contacts/{source}", headers=admin_headers)).status_code == 404
    kept = (await client.get(f"{API}/contacts/{keep}", headers=admin_headers)).json()
    assert kept["email"] == "jane@example.com"
    assert (await client.get(f"{API}/tasks/{task.json()['id']}", headers=admin_headers)).json()[
        "contact_id"
    ] == keep
    preserved_event = await client.get(
        f"{API}/calendar/events/{event.json()['id']}", headers=admin_headers
    )
    assert preserved_event.json()["contact_id"] == keep
    preserved_activities = await client.get(
        f"{API}/activities", params={"contact_id": keep}, headers=admin_headers
    )
    assert [row["id"] for row in preserved_activities.json()["items"]] == [activity.json()["id"]]
    linked = (
        await client.get(f"{API}/documents", params={"contact_id": keep}, headers=admin_headers)
    ).json()
    assert linked[0]["id"] == document["id"]
    updated = await client.put(
        path, json={"notes": "Updated", "contact_id": keep}, headers=admin_headers
    )
    assert updated.json()["notes"] == "Updated"
    scanned = await client.get(f"{path}/text", headers=admin_headers)
    assert scanned.json() == {"text": "Renewal terms", "truncated": False}
    assert (await client.get(f"{path}/text", headers=member_headers)).status_code == 404
    assert (await client.delete(path, headers=admin_headers)).status_code == 204
    assert not storage.files


async def test_automation_lead_routing_and_deadlines(
    client: AsyncClient,
    admin_headers: dict[str, str],
    member_headers: dict[str, str],
    super_admin_headers: dict[str, str],
    api_key_headers: dict[str, str],
) -> None:
    path = f"{API}/integrations/lead-routing"
    assert (await client.get(path, headers=admin_headers)).status_code == 403
    assert (await client.get(path, headers=super_admin_headers)).json()["enabled"] is False
    config = {"enabled": True, "response_hours": 4}
    assert (await client.put(path, json=config, headers=super_admin_headers)).json() == config

    owners = set()
    for index in range(2):
        response = await client.post(
            f"{API}/integrations/leads",
            json={
                "first_name": "Lead",
                "email": f"lead{index}@example.com",
                "company_name": "Example",
            },
            headers=api_key_headers,
        )
        assert response.status_code == 201, response.text
        owners.add(response.json()["owner_id"])
    assert len(owners) == 2

    incoming = (await client.get(f"{API}/dashboard/follow-ups", headers=admin_headers)).json()
    assert len(incoming) == 1
    assert incoming[0]["response_due_at"]
    assert incoming[0]["response_overdue"] is False
    tomorrow = today_utc() + timedelta(days=1)
    task = await client.post(
        f"{API}/tasks",
        json={"title": "Lead check", "due_date": tomorrow.isoformat()},
        headers=admin_headers,
    )
    assert task.status_code == 201
    window = {"start": today_utc().isoformat(), "end": (tomorrow + timedelta(days=1)).isoformat()}
    own = await client.get(f"{API}/calendar/deadlines", params=window, headers=admin_headers)
    assert own.json() == [
        {
            "id": task.json()["id"],
            "title": "Lead check",
            "day": tomorrow.isoformat(),
            "kind": "task",
        }
    ]
    assert (
        await client.get(f"{API}/calendar/deadlines", params=window, headers=member_headers)
    ).json() == []


async def test_webhook_history_and_retry(
    client: AsyncClient,
    admin_headers: dict[str, str],
    super_admin_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    created = await client.post(
        f"{API}/webhooks",
        json={"event": "deal.won", "target_url": "https://n8n.example.com/sales"},
        headers=super_admin_headers,
    )
    assert created.status_code == 201
    requests = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(502 if len(requests) == 1 else 200)

    real_client = httpx.AsyncClient

    def transport(**kwargs: Any) -> httpx.AsyncClient:
        return real_client(transport=httpx.MockTransport(handler), **kwargs)

    monkeypatch.setattr(delivery.httpx, "AsyncClient", transport)
    await delivery.deliver_event(Event.DEAL_WON, {"id": "deal-1"})
    path = f"{API}/webhooks/deliveries"
    assert (await client.get(path, headers=admin_headers)).status_code == 403
    row = (await client.get(path, headers=super_admin_headers)).json()[0]
    assert row["attempts"] == 1 and row["error"] == "HTTP 502"
    assert "payload" not in row
    retry = f"{path}/{row['id']}/retry"
    result = (await client.post(retry, headers=super_admin_headers)).json()
    assert result["attempts"] == 2 and result["delivered"]
    assert requests[0].content == requests[1].content
    assert requests[0].headers["X-AutoCRM-Delivery"] == requests[1].headers["X-AutoCRM-Delivery"]
    assert (await client.post(retry, headers=super_admin_headers)).status_code == 409


async def test_failed_webhooks_are_retried_automatically(
    client: AsyncClient,
    super_admin_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await client.post(
        f"{API}/webhooks",
        json={"event": "deal.won", "target_url": "https://n8n.example.com/sales"},
        headers=super_admin_headers,
    )
    statuses = [502, 200]
    real_client = httpx.AsyncClient

    def transport(**kwargs: Any) -> httpx.AsyncClient:
        handler = httpx.MockTransport(lambda _: httpx.Response(statuses.pop(0)))
        return real_client(transport=handler, **kwargs)

    monkeypatch.setattr(delivery.httpx, "AsyncClient", transport)
    await delivery.deliver_event(Event.DEAL_WON, {"id": "deal-1"})
    assert await delivery.retry_due_deliveries() == 0  # not due for a minute

    async with engine.begin() as connection:
        await connection.execute(text("UPDATE webhook_deliveries SET next_attempt_at = now()"))
    assert await delivery.retry_due_deliveries() == 1

    history = await client.get(f"{API}/webhooks/deliveries", headers=super_admin_headers)
    row = history.json()[0]
    assert row["delivered"] and row["attempts"] == 2 and row["next_attempt_at"] is None


async def test_provider_import_dedupes_and_links_to_owned_contacts(
    client: AsyncClient,
    admin_headers: dict[str, str],
    member_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(sync.settings, "google_sync_client_id", "test-client")
    monkeypatch.setattr(sync.settings, "google_sync_client_secret", "test-secret")
    result = await client.post(
        f"{API}/contacts",
        json={"first_name": "Jane", "email": "jane@example.com"},
        headers=admin_headers,
    )
    contact = result.json()["id"]
    start = utc_now() + timedelta(days=1)
    meeting = ExternalEvent(
        "meeting", "Renewal", start, start + timedelta(hours=1), ("jane@example.com",)
    )
    mail = ExternalMail("reply", "jane@example.com", "Re: Renewal", utc_now())

    async def exchange(*_: object) -> Tokens:
        return Tokens("temporary-provider-token", "standing-token")

    async def account(*_: object):
        return "acct", [meeting], [mail]

    from app.modules.workspace_sync.providers import Provider, Tokens

    monkeypatch.setattr(Provider, "exchange", exchange)
    monkeypatch.setattr(sync, "fetch_account", account)
    base = f"{API}/workspace-sync/google"
    options = (await client.post(f"{base}/start", headers=admin_headers)).json()
    query = parse_qs(urlparse(options["url"]).query)
    assert query["code_challenge_method"] == ["S256"]
    payload = {"state": query["state"][0], "code": "temporary-code"}
    assert (
        await client.post(f"{base}/complete", json=payload, headers=member_headers)
    ).status_code == 400
    first = await client.post(f"{base}/complete", json=payload, headers=admin_headers)
    assert first.json() == {"events_added": 1, "events_updated": 0, "emails_logged": 1}
    second = await client.post(f"{base}/complete", json=payload, headers=admin_headers)
    assert second.json() == {"events_added": 0, "events_updated": 0, "emails_logged": 0}
    events = (
        await client.get(
            f"{API}/calendar/events",
            params={"start": utc_now().isoformat(), "end": (start + timedelta(days=1)).isoformat()},
            headers=admin_headers,
        )
    ).json()
    assert events[0]["contact_id"] == contact
    activity = (
        await client.get(f"{API}/activities", params={"contact_id": contact}, headers=admin_headers)
    ).json()
    assert activity["items"][0]["subject"] == "Re: Renewal"

    # Nothing is kept unless the admin asked to keep syncing.
    connections = f"{API}/workspace-sync/connections"
    assert (await client.get(connections, headers=admin_headers)).json() == []
    options = (await client.post(f"{base}/start?keep=true", headers=admin_headers)).json()
    query = parse_qs(urlparse(options["url"]).query)
    assert query["access_type"] == ["offline"]
    payload = {"state": query["state"][0], "code": "temporary-code"}
    await client.post(f"{base}/complete", json=payload, headers=admin_headers)
    async with SessionFactory() as session:
        stored = (await session.scalars(select(SyncConnection))).one()
        assert "standing-token" not in stored.refresh_token
        stored.last_synced_at = None
        await session.commit()

    async def refresh(_: object, __: object, token: str) -> Tokens:
        assert token == "standing-token"
        return Tokens("next-access-token")

    monkeypatch.setattr(Provider, "refresh", refresh)
    monkeypatch.setattr(scheduled, "fetch_account", account)
    assert await scheduled.sync_due_connections() == 1
    assert await scheduled.sync_due_connections() == 0  # not due again yet
    listed = (await client.get(connections, headers=admin_headers)).json()
    assert [(c["provider"], c["failed"]) for c in listed] == [("google", False)]
    gone = await client.delete(f"{connections}/google", headers=admin_headers)
    assert gone.status_code == 204
    assert (await client.get(connections, headers=admin_headers)).json() == []


async def test_daily_reminder_goes_once_to_admins_with_follow_ups(
    client: AsyncClient,
    admin_headers: dict[str, str],
    member_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await client.post(
        f"{API}/tasks",
        json={"title": "Call Jo", "due_date": "2020-01-01"},
        headers=admin_headers,
    )
    sent: list[Mail] = []

    class Outbox:
        async def send(self, mail: Mail) -> None:
            sent.append(mail)

    monkeypatch.setattr(reminders, "get_mailer", Outbox)
    assert await reminders.send_due_reminders() == 0  # switched off

    monkeypatch.setattr(settings, "daily_reminders", True)
    monkeypatch.setattr(settings, "reminder_hour_utc", 0)
    assert await reminders.send_due_reminders() == 1
    assert "Call Jo" in sent[0].text and "follow-ups" in sent[0].subject
    assert await reminders.send_due_reminders() == 0


async def test_custom_fields_are_validated_and_private(
    client: AsyncClient,
    super_admin_headers: dict[str, str],
    admin_headers: dict[str, str],
    member_headers: dict[str, str],
) -> None:
    async def field(**body: Any) -> str:
        response = await client.post(
            f"{API}/custom-fields",
            json={"entity": "contact", **body},
            headers=super_admin_headers,
        )
        assert response.status_code == 201, response.text
        return response.json()["id"]

    size = await field(label="Team size", type="number")
    plan = await field(label="Plan", type="select", options=["Basic", "Pro"])
    contact = (
        await client.post(f"{API}/contacts", json={"first_name": "Jo"}, headers=admin_headers)
    ).json()
    url = f"{API}/custom-fields/values/contact/{contact['id']}"

    async def put(values: dict[str, str], headers: dict[str, str] = admin_headers):
        return await client.put(url, json={"values": values}, headers=headers)

    assert (await put({size: "12", plan: "Pro"})).json()["values"] == {size: "12", plan: "Pro"}
    assert (await put({size: "many"})).status_code == 400
    assert (await put({plan: "Gold"})).status_code == 400
    assert (await put({size: ""})).json()["values"] == {plan: "Pro"}
    assert (await put({plan: "Basic"}, member_headers)).status_code == 404

    await client.delete(f"{API}/custom-fields/{plan}", headers=super_admin_headers)
    assert (await client.get(url, headers=admin_headers)).json()["values"] == {}
