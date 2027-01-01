from datetime import timedelta
from typing import Any

import pytest
from httpx import AsyncClient
from sqlalchemy import text

from app.core.database import engine
from app.core.events import Event
from app.shared.utils import today_utc, utc_now


async def _stages(client: AsyncClient, headers: dict[str, str]) -> dict[str, dict[str, Any]]:
    response = await client.get("/api/v1/pipeline/stages", headers=headers)
    return {stage["name"]: stage for stage in response.json()}


async def test_pipeline_stages_are_seeded_in_order(
    client: AsyncClient, admin_headers: dict[str, str]
) -> None:
    response = await client.get("/api/v1/pipeline/stages", headers=admin_headers)
    names = [stage["name"] for stage in response.json()]
    assert names == ["Qualification", "Proposal", "Negotiation", "Won", "Lost"]


async def test_create_deal_defaults_to_first_stage(
    client: AsyncClient, admin_headers: dict[str, str]
) -> None:
    response = await client.post(
        "/api/v1/deals", json={"title": "Big deal", "value": "1234.50"}, headers=admin_headers
    )
    assert response.status_code == 201, response.text
    deal = response.json()
    assert deal["value"] == 1234.5
    assert deal["currency"] == "USD"
    assert deal["stage"]["name"] == "Qualification"
    assert deal["contact"] is None
    assert deal["owner"]["full_name"] == "Ada Admin"


async def test_stage_change_to_won_emits_events(
    client: AsyncClient,
    admin_headers: dict[str, str],
    published_events: list[tuple[Event, dict[str, Any]]],
) -> None:
    stages = await _stages(client, admin_headers)
    deal = (
        await client.post(
            "/api/v1/deals", json={"title": "Renewal", "value": 500}, headers=admin_headers
        )
    ).json()
    published_events.clear()  # ignore deal.created

    response = await client.patch(
        f"/api/v1/deals/{deal['id']}/stage",
        json={"stage_id": stages["Won"]["id"]},
        headers=admin_headers,
    )

    assert response.status_code == 200
    assert response.json()["stage"]["is_won"] is True
    assert response.json()["closed_at"] is not None
    assert [event for event, _ in published_events] == [Event.DEAL_STAGE_CHANGED, Event.DEAL_WON]
    stage_changed = published_events[0][1]
    assert stage_changed["previous_stage"]["name"] == "Qualification"
    assert stage_changed["stage"]["name"] == "Won"


async def test_patch_with_stage_id_also_emits_stage_events(
    client: AsyncClient,
    admin_headers: dict[str, str],
    published_events: list[tuple[Event, dict[str, Any]]],
) -> None:
    stages = await _stages(client, admin_headers)
    deal = (await client.post("/api/v1/deals", json={"title": "X"}, headers=admin_headers)).json()
    published_events.clear()

    response = await client.patch(
        f"/api/v1/deals/{deal['id']}",
        json={"title": "X v2", "stage_id": stages["Lost"]["id"]},
        headers=admin_headers,
    )

    assert response.json()["title"] == "X v2"
    assert [event for event, _ in published_events] == [Event.DEAL_STAGE_CHANGED, Event.DEAL_LOST]


async def test_same_stage_does_not_emit(
    client: AsyncClient,
    admin_headers: dict[str, str],
    published_events: list[tuple[Event, dict[str, Any]]],
) -> None:
    deal = (await client.post("/api/v1/deals", json={"title": "Y"}, headers=admin_headers)).json()
    published_events.clear()

    await client.patch(
        f"/api/v1/deals/{deal['id']}/stage",
        json={"stage_id": deal["stage_id"]},
        headers=admin_headers,
    )
    assert published_events == []


async def test_dashboard_summary(client: AsyncClient, admin_headers: dict[str, str]) -> None:
    stages = await _stages(client, admin_headers)
    await client.post("/api/v1/deals", json={"title": "Open", "value": 100}, headers=admin_headers)
    won = (
        await client.post(
            "/api/v1/deals", json={"title": "Won", "value": 40}, headers=admin_headers
        )
    ).json()
    await client.patch(
        f"/api/v1/deals/{won['id']}/stage",
        json={"stage_id": stages["Won"]["id"]},
        headers=admin_headers,
    )
    await client.post("/api/v1/contacts", json={"first_name": "Lead"}, headers=admin_headers)
    await client.post(
        "/api/v1/tasks", json={"title": "Old task", "due_date": "2020-01-01"}, headers=admin_headers
    )

    response = await client.get("/api/v1/dashboard/summary", headers=admin_headers)

    assert response.status_code == 200
    summary = response.json()
    assert summary["open_pipeline_value"] == 100
    assert summary["won_value"] == 40
    assert summary["new_leads"] == 1
    assert summary["overdue_tasks"] == 1
    by_stage = {row["stage_name"]: row for row in summary["pipeline_by_stage"]}
    assert by_stage["Qualification"]["deal_count"] == 1
    assert by_stage["Won"]["total_value"] == 40
    assert [task["title"] for task in summary["my_tasks"]] == ["Old task"]
    today = summary["trends"][-1]
    assert (today["won_value"], today["deals_won"], today["new_deals"]) == (40, 1, 2)
    assert {p["priority"]: p["count"] for p in summary["open_tasks_by_priority"]}["medium"] == 1
    assert len(summary["activity_by_day"]) == 30


async def test_dashboard_compares_a_period_with_the_one_before(
    client: AsyncClient, admin_headers: dict[str, str]
) -> None:
    stages = await _stages(client, admin_headers)
    today = today_utc()

    async def closed(title: str, value: int, stage: str, days_ago: int) -> None:
        body = {"title": title, "value": value, "stage_id": stages[stage]["id"]}
        deal = (await client.post("/api/v1/deals", json=body, headers=admin_headers)).json()
        async with engine.begin() as conn:
            await conn.execute(
                text("UPDATE deals SET closed_at = :at WHERE id = :id"),
                {"at": utc_now() - timedelta(days=days_ago), "id": deal["id"]},
            )

    # The period is days 10-19 ago; the ten days before it are 20-29 ago.
    await closed("In", 100, "Won", 15)
    await closed("Before", 70, "Won", 25)
    await closed("Before, lost", 5, "Lost", 25)
    await closed("After", 11, "Won", 2)
    await closed("Long ago", 13, "Won", 40)
    params = {"start": str(today - timedelta(19)), "end": str(today - timedelta(10))}

    response = await client.get("/api/v1/dashboard/summary", params=params, headers=admin_headers)

    summary = response.json()
    previous = summary["previous"]
    assert (summary["won_value"], summary["win_rate"]) == (100, 1)
    assert (previous["won_value"], previous["win_rate"]) == (70, 1 / 2)
    assert (summary["team"][0]["won_value"], summary["team"][0]["previous_won_value"]) == (100, 70)
    assert sum(row["won_value"] for row in summary["trends"]) == 100
    assert sum(row["won_value"] for row in previous["trends"]) == 70
    assert len(summary["activity_by_day"]) == 10
    assert summary["period"]["previous"] == {
        "start": str(today - timedelta(29)),
        "end": str(today - timedelta(20)),
    }


@pytest.mark.parametrize(
    "params",
    [
        {"start": "2026-02-01", "end": "2026-01-01"},
        {"start": "2024-01-01", "end": "2026-01-01"},
        {"start": "1999-12-01", "end": "1999-12-31"},
        {"start": "soon"},
    ],
)
async def test_dashboard_rejects_a_bad_period(
    client: AsyncClient, admin_headers: dict[str, str], params: dict[str, str]
) -> None:
    response = await client.get("/api/v1/dashboard/summary", params=params, headers=admin_headers)

    assert response.status_code == 422


async def test_dashboard_rates_lists_and_team(
    client: AsyncClient,
    admin_headers: dict[str, str],
    member_headers: dict[str, str],
    super_admin_headers: dict[str, str],
) -> None:
    stages = await _stages(client, admin_headers)
    today = today_utc()

    async def deal(headers: dict[str, str], **body: Any) -> dict[str, Any]:
        return (await client.post("/api/v1/deals", json=body, headers=headers)).json()

    async def task(title: str, due: Any) -> None:
        body = {"title": title, "due_date": due.isoformat()}
        await client.post("/api/v1/tasks", json=body, headers=admin_headers)

    soon = await deal(
        member_headers, title="Soon", value=300, expected_close_date=str(today + timedelta(5))
    )
    await deal(
        admin_headers, title="Later", value=1, expected_close_date=str(today + timedelta(60))
    )
    for title, value, stage in [("W1", 100, "Won"), ("W2", 50, "Won"), ("L1", 10, "Lost")]:
        await deal(admin_headers, title=title, value=value, stage_id=stages[stage]["id"])
    contact = (
        await client.post("/api/v1/contacts", json={"first_name": "C"}, headers=admin_headers)
    ).json()
    await client.post(
        "/api/v1/activities",
        json={"type": "call", "subject": "Hi", "contact_id": contact["id"]},
        headers=admin_headers,
    )
    await task("Today", today)
    await task("Friday", today + timedelta(3))
    await task("Late", today - timedelta(2))

    summary = (await client.get("/api/v1/dashboard/summary", headers=admin_headers)).json()

    assert (summary["deals_won"], summary["deals_lost"]) == (2, 1)
    assert summary["win_rate"] == 2 / 3
    assert summary["average_deal_size"] == 75
    assert (summary["tasks_due_today"], summary["tasks_due_this_week"]) == (1, 2)
    assert [t["title"] for t in summary["overdue_task_list"]] == ["Late"]
    assert summary["deals_closing_soon"] == []
    assert {r["status"]: r["count"] for r in summary["contacts_by_status"]}["lead"] == 1
    assert {r["type"]: r["count"] for r in summary["activities_by_type"]} == {
        "note": 0,
        "call": 1,
        "email": 0,
        "meeting": 0,
        "whatsapp": 0,
    }
    team = [
        (m["user"]["full_name"], m["open_deals_value"], m["won_value"], m["open_tasks"])
        for m in summary["team"]
    ]
    assert team == [("Ada Admin", 1, 150, 3)]

    assert summary["activity_by_day"][-1] == {"day": str(today), "count": 1}
    assert sum(month["deal_count"] for month in summary["forecast"]) == 1
    assert summary["trends"][-1]["deals_lost"] == 1

    boss = (await client.get("/api/v1/dashboard/summary", headers=super_admin_headers)).json()
    assert [d["id"] for d in boss["deals_closing_soon"]] == [soon["id"]]
    boss_team = [(m["user"]["full_name"], m["open_deals_value"]) for m in boss["team"]]
    assert boss_team == [("Ada Admin", 1), ("Max Admin", 300)]


async def test_deal_crud_and_filters(client: AsyncClient, admin_headers: dict[str, str]) -> None:
    stages = await _stages(client, admin_headers)
    company = (
        await client.post("/api/v1/companies", json={"name": "Acme"}, headers=admin_headers)
    ).json()
    contact = (
        await client.post("/api/v1/contacts", json={"first_name": "Jo"}, headers=admin_headers)
    ).json()
    pilot = (
        await client.post(
            "/api/v1/deals",
            json={
                "title": "Acme pilot",
                "contact_id": contact["id"],
                "company_id": company["id"],
                "stage_id": stages["Proposal"]["id"],
            },
            headers=admin_headers,
        )
    ).json()
    await client.post("/api/v1/deals", json={"title": "Other"}, headers=admin_headers)

    async def titles(query: str) -> list[str]:
        response = await client.get(f"/api/v1/deals?{query}", headers=admin_headers)
        return [deal["title"] for deal in response.json()["items"]]

    assert await titles(f"stage_id={stages['Proposal']['id']}") == ["Acme pilot"]
    assert await titles(f"contact_id={contact['id']}") == ["Acme pilot"]
    assert await titles(f"company_id={company['id']}") == ["Acme pilot"]
    assert await titles(f"owner_id={pilot['owner_id']}") == ["Other", "Acme pilot"]
    assert await titles("search=pilot") == ["Acme pilot"]

    fetched = await client.get(f"/api/v1/deals/{pilot['id']}", headers=admin_headers)
    assert fetched.json()["company"]["name"] == "Acme"
    assert fetched.json()["contact"]["first_name"] == "Jo"

    deleted = await client.delete(f"/api/v1/deals/{pilot['id']}", headers=admin_headers)
    assert deleted.status_code == 204
    missing = await client.get(f"/api/v1/deals/{pilot['id']}", headers=admin_headers)
    assert missing.status_code == 404


async def test_reopening_a_won_deal_clears_closed_at(
    client: AsyncClient, admin_headers: dict[str, str]
) -> None:
    stages = await _stages(client, admin_headers)
    deal = (
        await client.post(
            "/api/v1/deals",
            json={"title": "Z", "stage_id": stages["Won"]["id"]},
            headers=admin_headers,
        )
    ).json()
    assert deal["closed_at"] is not None

    response = await client.patch(
        f"/api/v1/deals/{deal['id']}/stage",
        json={"stage_id": stages["Negotiation"]["id"]},
        headers=admin_headers,
    )

    assert response.json()["closed_at"] is None


async def test_monthly_target_shows_progress_and_zero_removes_it(
    client: AsyncClient, admin_headers: dict[str, str], super_admin_headers: dict[str, str]
) -> None:
    stages = await _stages(client, admin_headers)
    me = (await client.get("/api/v1/auth/me", headers=admin_headers)).json()
    url = f"/api/v1/users/{me['id']}"
    await client.patch(url, json={"monthly_target": 1000}, headers=super_admin_headers)
    await client.post(
        "/api/v1/deals",
        json={"title": "Z", "value": 250, "stage_id": stages["Won"]["id"]},
        headers=admin_headers,
    )

    summary = await client.get("/api/v1/dashboard/summary", headers=admin_headers)
    assert [(t["target"], t["won"]) for t in summary.json()["targets"]] == [(1000.0, 250.0)]

    await client.patch(url, json={"monthly_target": 0}, headers=super_admin_headers)
    summary = await client.get("/api/v1/dashboard/summary", headers=admin_headers)
    assert summary.json()["targets"] == []


async def test_lost_reason_is_kept_only_while_the_deal_is_lost(
    client: AsyncClient, admin_headers: dict[str, str]
) -> None:
    stages = await _stages(client, admin_headers)
    deal = (
        await client.post("/api/v1/deals", json={"title": "Z", "value": 40}, headers=admin_headers)
    ).json()
    url = f"/api/v1/deals/{deal['id']}/stage"

    async def move(stage: str, **extra: str) -> dict[str, Any]:
        body = {"stage_id": stages[stage]["id"], **extra}
        return (await client.patch(url, json=body, headers=admin_headers)).json()

    assert (await move("Lost", lost_reason="price"))["lost_reason"] == "price"
    summary = await client.get("/api/v1/dashboard/summary", headers=admin_headers)
    assert summary.json()["lost_reasons"] == [{"reason": "price", "count": 1, "total_value": 40.0}]
    assert summary.json()["previous"]["lost_reasons"] == []

    assert (await move("Proposal", lost_reason="price"))["lost_reason"] is None


async def test_bulk_changes_only_touch_your_own_records(
    client: AsyncClient, admin_headers: dict[str, str], member_headers: dict[str, str]
) -> None:
    stages = await _stages(client, admin_headers)

    async def new(path: str, body: dict[str, Any], headers: dict[str, str]) -> str:
        return (await client.post(f"/api/v1/{path}", json=body, headers=headers)).json()["id"]

    mine = await new("deals", {"title": "Mine"}, admin_headers)
    theirs = await new("deals", {"title": "Theirs"}, member_headers)
    lost = {"action": "move", "stage_id": stages["Lost"]["id"], "lost_reason": "timing"}
    moved = await client.post(
        "/api/v1/deals/bulk", json={"ids": [mine, theirs], **lost}, headers=admin_headers
    )
    assert moved.json() == {"count": 1}

    contact = await new("contacts", {"first_name": "Jo", "tags": ["a"]}, admin_headers)
    url = "/api/v1/contacts/bulk"
    for body in (
        {"action": "add_tag", "tag": "vip"},
        {"action": "set_status", "status": "customer"},
    ):
        done = await client.post(url, json={"ids": [contact], **body}, headers=admin_headers)
        assert done.json() == {"count": 1}
    saved = (await client.get(f"/api/v1/contacts/{contact}", headers=admin_headers)).json()
    assert (saved["tags"], saved["status"]) == (["a", "vip"], "customer")
    assert (
        await client.post(url, json={"ids": [contact], "action": "add_tag"}, headers=admin_headers)
    ).status_code == 422

    gone = await client.post(
        url, json={"ids": [contact], "action": "delete"}, headers=admin_headers
    )
    assert gone.json() == {"count": 1}
    dropped = await client.post(
        "/api/v1/deals/bulk", json={"ids": [mine], "action": "delete"}, headers=admin_headers
    )
    assert dropped.json() == {"count": 1}
