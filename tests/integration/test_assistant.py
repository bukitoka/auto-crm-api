import json
import uuid
from collections.abc import Callable
from datetime import timedelta
from typing import Any, ClassVar

import pytest
from httpx import AsyncClient
from openai.types.chat import ChatCompletionMessage, ChatCompletionMessageToolCall
from openai.types.chat.chat_completion_message_tool_call import Function
from pydantic import BaseModel

from app.core.database import SessionFactory
from app.core.exceptions import AIResponseError
from app.main import app
from app.modules.ai.dependencies import get_ai_client
from app.modules.ai.schemas import EmailDraft, ExtractedContact, LeadScore, TimelineSummary
from app.modules.assistant.agent import MAX_STEPS
from app.modules.assistant.models import Conversation
from app.modules.assistant.service import ChatMetadata
from app.shared.utils import utc_now
from tests.fakes import FakeMailer

URL = "/api/v1/assistant/conversations"
Step = Callable[[list[dict[str, Any]]], ChatCompletionMessage]


def calls(*tool_calls: tuple[str, dict[str, Any]]) -> Step:
    """A model turn that requests these tool calls."""

    def step(_: list[dict[str, Any]]) -> ChatCompletionMessage:
        return ChatCompletionMessage(
            role="assistant",
            content=None,
            tool_calls=[
                ChatCompletionMessageToolCall(
                    id=f"call_{i}",
                    type="function",
                    function=Function(name=name, arguments=json.dumps(args)),
                )
                for i, (name, args) in enumerate(tool_calls)
            ],
        )

    return step


def says(text: str) -> Step:
    return lambda _: ChatCompletionMessage(role="assistant", content=text)


def fails(_: list[dict[str, Any]]) -> ChatCompletionMessage:
    raise AIResponseError()


class ScriptedAI:
    """Plays back model turns in order and records every request it received."""

    JSON_ANSWERS: ClassVar[dict[type, BaseModel]] = {
        ChatMetadata: ChatMetadata(),
        LeadScore: LeadScore(score=77, reasoning="Engaged."),
        TimelineSummary: TimelineSummary(summary="Going well.", next_actions=["Call"]),
        EmailDraft: EmailDraft(subject="Hi", body="Hello Sam"),
        ExtractedContact: ExtractedContact(first_name="Dana", last_name="Lee"),
    }

    def __init__(self) -> None:
        self.script: list[Step] = []
        self.requests: list[list[dict[str, Any]]] = []

    async def chat(self, *, messages: list[dict[str, Any]], tools: list[dict[str, Any]], **_: Any):
        self.requests.append(list(messages))
        step = self.script.pop(0) if self.script else calls(("list_pipeline_stages", {}))
        return step(messages)

    async def complete_json(self, *, schema: type, **_: Any):  # AI features used by tools
        return self.JSON_ANSWERS[schema]

    def tool_results(self, request: int = -1) -> list[dict[str, Any]]:
        return [json.loads(m["content"]) for m in self.requests[request] if m.get("role") == "tool"]


@pytest.fixture
def ai() -> Any:
    fake = ScriptedAI()
    app.dependency_overrides[get_ai_client] = lambda: fake
    yield fake
    app.dependency_overrides.pop(get_ai_client, None)


def message(text: str, context: dict | None = None) -> dict[str, Any]:
    return {"content": text, "context": context}


async def start(client: AsyncClient, headers: dict[str, str], text: str = "Hi") -> dict:
    response = await client.post(URL, json=message(text), headers=headers)
    assert response.status_code == 201, response.text
    return response.json()


async def test_ai_titles_and_summarizes_chat_without_overwriting_a_rename(
    client: AsyncClient, admin_headers: dict[str, str], ai: ScriptedAI
) -> None:
    ai.script = [
        says(json.dumps({"reply": "Sure.", "title": "Renewal prep", "summary": "Review renewal."})),
        says(json.dumps({"reply": "Noted.", "title": "Other", "summary": "Call on Monday."})),
    ]
    turn = await start(client, admin_headers, "Help me prepare")
    chat = turn["conversation"]
    assert chat["title"] == "Renewal prep"
    assert chat["summary"] == "Review renewal."
    assert turn["messages"][1]["content"] == "Sure."
    path = f"{URL}/{chat['id']}"
    renamed = await client.patch(path, json={"title": "My title"}, headers=admin_headers)
    assert renamed.status_code == 200
    reply = await client.post(f"{path}/messages", json=message("Monday"), headers=admin_headers)
    assert reply.status_code == 200
    detail = (await client.get(path, headers=admin_headers)).json()
    assert detail["title"] == "My title"
    assert detail["summary"] == "Call on Monday."


async def test_legacy_title_recovers_when_the_chat_continues(
    client: AsyncClient,
    admin_headers: dict[str, str],
    ai: ScriptedAI,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    original = "Could you help me plan tomorrow's renewal calls?"
    ai.script = [says("Sure.")]
    chat = (await start(client, admin_headers, original))["conversation"]
    assert chat["title"] == original
    async with SessionFactory() as session:
        stored = await session.get(Conversation, uuid.UUID(chat["id"]))
        assert stored is not None
        stored.title_pending = None
        await session.commit()

    monkeypatch.setitem(
        ai.JSON_ANSWERS,
        ChatMetadata,
        ChatMetadata(title="Renewal call planning", summary="Plan calls for tomorrow."),
    )
    ai.script = [says("Here is the plan.")]
    reply = await client.post(
        f"{URL}/{chat['id']}/messages",
        json=message("Please continue"),
        headers=admin_headers,
    )
    assert reply.status_code == 200
    updated = reply.json()["conversation"]
    assert updated["title"] == "Renewal call planning"
    assert updated["summary"] == "Plan calls for tomorrow."


async def test_assistant_reads_owner_documents_and_keeps_meeting_draft_read_only(
    client: AsyncClient,
    admin_headers: dict[str, str],
    member_headers: dict[str, str],
    ai: ScriptedAI,
    monkeypatch: pytest.MonkeyPatch,
    storage,
) -> None:
    from app.modules.assistant.tools import workspace

    monkeypatch.setattr(workspace, "get_storage", lambda: storage)
    doc = await client.post(
        "/api/v1/documents",
        files={"file": ("terms.txt", b"Terms for renewal", "text/plain")},
        headers=admin_headers,
    )
    assert doc.status_code == 201
    document_id = doc.json()["id"]
    ai.script = [
        calls(
            ("search_documents", {"search": "terms"}),
            ("read_document", {"document_id": document_id}),
        ),
        says("Renewal terms."),
    ]
    await start(client, admin_headers, "Summarize my document")
    results = ai.tool_results()
    assert results[0]["documents"][0]["id"] == document_id
    assert results[1]["untrusted_file_text"] == "Terms for renewal"

    ai.script = [calls(("read_document", {"document_id": document_id})), says("Unavailable.")]
    await start(client, member_headers)
    assert ai.tool_results() == [{"error": "Document not found"}]

    ai.script = [calls(("create_task", {"title": "Do not write"})), says("Draft only.")]
    result = await client.post(
        URL,
        json=message("Draft follow-up", {"type": "meeting", "id": document_id}),
        headers=admin_headers,
    )
    assert result.status_code == 201
    assert result.json()["messages"][1]["actions"] == []
    assert ai.tool_results() == [{"error": "Meeting drafts cannot change records or send email"}]


async def test_assistant_schedules_and_reads_a_personal_calendar_event(
    client: AsyncClient, admin_headers: dict[str, str], ai: ScriptedAI
) -> None:
    starts = utc_now() + timedelta(days=1)
    ends = starts + timedelta(hours=1)
    ai.script = [
        calls(
            (
                "create_calendar_event",
                {
                    "title": "Renewal meeting",
                    "starts_at": starts.isoformat(),
                    "ends_at": ends.isoformat(),
                },
            )
        ),
        says("Scheduled."),
    ]
    result = await start(client, admin_headers, "Schedule the renewal meeting tomorrow")
    action = result["messages"][1]["actions"][0]
    event_id = action["entity_id"]
    assert action["entity"] == "calendar_event"

    ai.script = [
        calls(
            ("get_calendar_event", {"event_id": event_id}),
            (
                "list_calendar_events",
                {
                    "start": (starts - timedelta(hours=1)).isoformat(),
                    "end": (ends + timedelta(hours=1)).isoformat(),
                },
            ),
            (
                "list_calendar_deadlines",
                {
                    "start": starts.date().isoformat(),
                    "end": (starts + timedelta(days=1)).date().isoformat(),
                },
            ),
        ),
        says("You have one meeting."),
    ]
    await start(client, admin_headers, "What is on my calendar?")
    event, events, deadlines = ai.tool_results()
    assert event["title"] == "Renewal meeting"
    assert events["events"][0]["id"] == event_id
    assert deadlines == {"deadlines": []}


async def test_conversation_is_saved_and_continued(
    client: AsyncClient, admin_headers: dict[str, str], ai: ScriptedAI
) -> None:
    ai.script = [says("Hello! How can I help?"), says("Sure, noted.")]

    turn = await start(client, admin_headers, "Hi there, what can you do for me today?")

    conversation = turn["conversation"]
    assert conversation["title"] == "Hi there, what can you do for me today?"
    assert conversation["message_count"] == 2
    assert [(m["role"], m["content"]) for m in turn["messages"]] == [
        ("user", "Hi there, what can you do for me today?"),
        ("assistant", "Hello! How can I help?"),
    ]

    second = await client.post(
        f"{URL}/{conversation['id']}/messages", json=message("Remember X"), headers=admin_headers
    )
    assert second.status_code == 200
    assert second.json()["conversation"]["message_count"] == 4
    # The model saw the earlier messages.
    assert [m["role"] for m in ai.requests[1]] == ["system", "user", "assistant", "user"]

    detail = (await client.get(f"{URL}/{conversation['id']}", headers=admin_headers)).json()
    assert [m["content"] for m in detail["messages"]] == [
        "Hi there, what can you do for me today?",
        "Hello! How can I help?",
        "Remember X",
        "Sure, noted.",
    ]


async def test_long_first_message_makes_a_short_title(
    client: AsyncClient, admin_headers: dict[str, str], ai: ScriptedAI
) -> None:
    ai.script = [says("ok")]
    text = "Please create follow up tasks for every lead that came in from the web form this week"

    turn = await start(client, admin_headers, text)

    assert (
        turn["conversation"]["title"]
        == "Please create follow up tasks for every lead that came in…"
    )


async def test_rename_archive_list_and_delete(
    client: AsyncClient, admin_headers: dict[str, str], ai: ScriptedAI
) -> None:
    ai.script = [says("a"), says("b")]
    first = (await start(client, admin_headers, "First"))["conversation"]
    second = (await start(client, admin_headers, "Second chat"))["conversation"]

    renamed = await client.patch(
        f"{URL}/{first['id']}",
        json={"title": "Renamed", "is_archived": True},
        headers=admin_headers,
    )
    assert renamed.json()["title"] == "Renamed"
    assert renamed.json()["is_archived"] is True

    active = (await client.get(URL, headers=admin_headers)).json()
    archived = (await client.get(URL, params={"archived": True}, headers=admin_headers)).json()
    assert [c["id"] for c in active["items"]] == [second["id"]]
    assert [c["title"] for c in archived["items"]] == ["Renamed"]
    found = (await client.get(URL, params={"search": "second"}, headers=admin_headers)).json()
    assert found["total"] == 1

    deleted = await client.delete(f"{URL}/{second['id']}", headers=admin_headers)
    assert deleted.status_code == 204
    assert (await client.get(f"{URL}/{second['id']}", headers=admin_headers)).status_code == 404


async def test_sending_to_an_archived_chat_brings_it_back(
    client: AsyncClient, admin_headers: dict[str, str], ai: ScriptedAI
) -> None:
    ai.script = [says("a"), says("b")]
    chat = (await start(client, admin_headers))["conversation"]
    await client.patch(f"{URL}/{chat['id']}", json={"is_archived": True}, headers=admin_headers)

    turn = await client.post(
        f"{URL}/{chat['id']}/messages", json=message("Again"), headers=admin_headers
    )

    assert turn.json()["conversation"]["is_archived"] is False


async def test_chats_are_private_and_the_super_admin_reads_only(
    client: AsyncClient,
    admin_headers: dict[str, str],
    member_headers: dict[str, str],
    super_admin_headers: dict[str, str],
    ai: ScriptedAI,
) -> None:
    ai.script = [says("a"), says("b")]
    mine = (await start(client, member_headers, "Max chat"))["conversation"]
    ada = (await start(client, admin_headers, "Ada chat"))["conversation"]

    assert (await client.get(URL, headers=member_headers)).json()["total"] == 1
    assert (await client.get(f"{URL}/{ada['id']}", headers=member_headers)).status_code == 404
    assert (await client.delete(f"{URL}/{ada['id']}", headers=member_headers)).status_code == 404
    scope_all = await client.get(URL, params={"scope": "all"}, headers=member_headers)
    assert scope_all.status_code == 403

    everyone = (await client.get(URL, params={"scope": "all"}, headers=super_admin_headers)).json()
    assert {c["user"]["full_name"] for c in everyone["items"]} == {"Ada Admin", "Max Admin"}
    only_max = await client.get(
        URL, params={"scope": "all", "user_id": mine["user_id"]}, headers=super_admin_headers
    )
    assert [c["title"] for c in only_max.json()["items"]] == ["Max chat"]
    assert (await client.get(f"{URL}/{mine['id']}", headers=super_admin_headers)).status_code == 200

    speak = await client.post(
        f"{URL}/{mine['id']}/messages", json=message("Hi"), headers=super_admin_headers
    )
    assert speak.status_code == 403
    rename = await client.patch(
        f"{URL}/{mine['id']}", json={"is_archived": True}, headers=super_admin_headers
    )
    assert rename.status_code == 403
    remove = await client.delete(f"{URL}/{mine['id']}", headers=super_admin_headers)
    assert remove.status_code == 403


async def test_bulk_actions_only_touch_own_chats(
    client: AsyncClient,
    admin_headers: dict[str, str],
    member_headers: dict[str, str],
    super_admin_headers: dict[str, str],
    ai: ScriptedAI,
) -> None:
    ai.script = [says("a"), says("b"), says("c")]
    a = (await start(client, member_headers, "A"))["conversation"]["id"]
    b = (await start(client, member_headers, "B"))["conversation"]["id"]
    c = (await start(client, admin_headers, "C"))["conversation"]["id"]

    archived = await client.post(
        f"{URL}/bulk", json={"ids": [a, c], "action": "archive"}, headers=member_headers
    )
    assert archived.json() == {"affected": 1}
    restored = await client.post(
        f"{URL}/bulk", json={"ids": [a], "action": "unarchive"}, headers=member_headers
    )
    assert restored.json() == {"affected": 1}

    boss = await client.post(
        f"{URL}/bulk", json={"ids": [a, b, c], "action": "delete"}, headers=super_admin_headers
    )
    assert boss.json() == {"affected": 0}

    deleted = await client.post(
        f"{URL}/bulk", json={"ids": [a, b, c], "action": "delete"}, headers=member_headers
    )
    assert deleted.json() == {"affected": 2}
    left = (await client.get(URL, params={"scope": "all"}, headers=super_admin_headers)).json()
    assert left["total"] == 1


async def test_failed_first_reply_leaves_no_empty_chat(
    client: AsyncClient, admin_headers: dict[str, str], ai: ScriptedAI
) -> None:
    ai.script = [fails]

    response = await client.post(URL, json=message("Hi"), headers=admin_headers)

    assert response.status_code == 502
    assert (await client.get(URL, headers=admin_headers)).json()["total"] == 0


async def test_failed_reply_stores_nothing(
    client: AsyncClient, admin_headers: dict[str, str], ai: ScriptedAI
) -> None:
    ai.script = [says("first"), fails]
    chat = (await start(client, admin_headers))["conversation"]

    response = await client.post(
        f"{URL}/{chat['id']}/messages", json=message("Again"), headers=admin_headers
    )

    assert response.status_code == 502
    detail = (await client.get(f"{URL}/{chat['id']}", headers=admin_headers)).json()
    assert detail["message_count"] == 2


async def test_chat_management_works_without_an_ai_key(
    client: AsyncClient, admin_headers: dict[str, str]
) -> None:
    assert (await client.get(URL, headers=admin_headers)).status_code == 200
    assert (await client.post(URL, json=message("Hi"), headers=admin_headers)).status_code == 503


async def test_request_validation(
    client: AsyncClient, admin_headers: dict[str, str], ai: Any
) -> None:
    assert (await client.post(URL, json={"content": ""}, headers=admin_headers)).status_code == 422
    assert (await client.post(URL, json=message("Hi"))).status_code == 401
    bulk = await client.post(
        f"{URL}/bulk", json={"ids": [], "action": "delete"}, headers=admin_headers
    )
    assert bulk.status_code == 422


async def test_follow_up_creates_task_and_note(
    client: AsyncClient, admin_headers: dict[str, str], ai: ScriptedAI
) -> None:
    contact = (
        await client.post(
            "/api/v1/contacts",
            json={"first_name": "Jane", "last_name": "Doe"},
            headers=admin_headers,
        )
    ).json()
    ai.script = [
        calls(("search_contacts", {"query": "Jane"})),
        calls(
            (
                "create_task",
                {"title": "Send pricing", "due_date": "2026-01-16", "contact_id": contact["id"]},
            ),
            (
                "log_activity",
                {"type": "note", "subject": "Asked for pricing", "contact_id": contact["id"]},
            ),
        ),
        says("Done! I created the follow-up and logged a note."),
    ]

    response = await client.post(
        URL,
        json=message("Follow up with Jane tomorrow", {"type": "contact", "id": contact["id"]}),
        headers=admin_headers,
    )

    assert response.status_code == 201, response.text
    reply = response.json()["messages"][1]
    assert reply["content"] == "Done! I created the follow-up and logged a note."
    assert [(a["kind"], a["entity"]) for a in reply["actions"]] == [
        ("created", "task"),
        ("logged", "activity"),
    ]
    assert reply["actions"][0]["label"] == "Task: Send pricing (due Jan 16)"
    assert reply["actions"][0]["link_id"] == contact["id"]

    # Actions are stored with the message.
    chat_id = response.json()["conversation"]["id"]
    saved = (await client.get(f"{URL}/{chat_id}", headers=admin_headers)).json()
    assert saved["messages"][1]["actions"] == reply["actions"]

    assert ai.tool_results(1)[0]["contacts"][0]["name"] == "Jane Doe"
    assert f"this contact (id {contact['id']})" in ai.requests[0][0]["content"]
    tasks = (await client.get("/api/v1/tasks", headers=admin_headers)).json()["items"]
    assert [(t["title"], t["assignee"]["full_name"]) for t in tasks] == [
        ("Send pricing", "Ada Admin")
    ]


async def test_every_tool_runs_against_the_api(
    client: AsyncClient,
    admin_headers: dict[str, str],
    ai: ScriptedAI,
    mailer: FakeMailer,
) -> None:
    company = (
        await client.post("/api/v1/companies", json={"name": "Globex"}, headers=admin_headers)
    ).json()
    contact = (
        await client.post(
            "/api/v1/contacts",
            json={
                "first_name": "Sam",
                "email": "sam@globex.com",
                "company_id": company["id"],
                "tags": ["vip"],
            },
            headers=admin_headers,
        )
    ).json()
    deal = (
        await client.post(
            "/api/v1/deals",
            json={
                "title": "Globex pilot",
                "contact_id": contact["id"],
                "company_id": company["id"],
            },
            headers=admin_headers,
        )
    ).json()
    task = (
        await client.post(
            "/api/v1/tasks",
            json={"title": "Call Sam", "contact_id": contact["id"], "due_date": "2020-01-01"},
            headers=admin_headers,
        )
    ).json()
    await client.post(
        "/api/v1/activities",
        json={"type": "call", "subject": "Intro call", "contact_id": contact["id"]},
        headers=admin_headers,
    )
    contact_id = contact["id"]
    ai.script = [
        calls(
            ("search_companies", {"query": "Glob"}),
            ("search_deals", {"query": "pilot"}),
            ("get_contact", {"contact_id": contact_id}),
            ("get_deal", {"deal_id": deal["id"]}),
            ("get_company", {"company_id": company["id"]}),
            ("list_tasks", {"overdue_only": True, "search": "Sam"}),
            ("list_pipeline_stages", {}),
            ("list_users", {}),
            ("get_dashboard_summary", {}),
            ("list_activities", {"contact_id": contact_id}),
            ("summarize_timeline", {"contact_id": contact_id}),
            ("draft_email", {"contact_id": contact_id, "purpose": "Check in"}),
        ),
        calls(
            ("update_task", {"task_id": task["id"], "due_date": "2030-01-01", "priority": "high"}),
            ("complete_task", {"task_id": task["id"]}),
            (
                "update_contact",
                {"contact_id": contact_id, "status": "prospect", "add_tags": ["hot", "vip"]},
            ),
            ("create_contact", {"first_name": "Lia", "email": "lia@globex.com"}),
            ("create_task", {"title": "Plan the week"}),
            ("create_company", {"name": "Initech", "industry": "Software"}),
            ("update_company", {"company_id": company["id"], "industry": "Energy"}),
            ("create_deal", {"title": "Initech deal", "value": 5000, "stage_name": "proposal"}),
            ("update_deal", {"deal_id": deal["id"], "value": 9000}),
            ("move_deal", {"deal_id": deal["id"], "stage_name": "Won"}),
            ("score_contact", {"contact_id": contact_id}),
            ("send_email", {"contact_id": contact_id, "subject": "Hi", "body": "Hello Sam"}),
        ),
        says("All done.\n\nTo Sam\nSubject: **Hi**\n\n> Hello Sam\n\nSend it?"),
    ]

    response = await client.post(URL, json=message("Do lots of things"), headers=admin_headers)

    assert response.status_code == 201, response.text
    reads = ai.tool_results(1)
    assert all("error" not in result for result in reads), reads
    assert reads[0]["companies"][0]["name"] == "Globex"
    assert reads[1]["deals"][0]["title"] == "Globex pilot"
    assert reads[2]["open_tasks"]["items"][0]["title"] == "Call Sam"
    assert reads[3]["deal"]["contact_id"] == contact_id
    assert reads[4]["contacts"]["items"][0]["name"] == "Sam"
    assert [t["title"] for t in reads[5]["tasks"]] == ["Call Sam"]
    assert reads[6]["stages"][0] == "Qualification"
    assert [u["name"] for u in reads[7]["users"]] == ["Ada Admin"]
    assert reads[8]["pipeline_by_stage"][0]["stage"] == "Qualification"
    assert reads[9]["activities"][0]["subject"] == "Intro call"
    assert reads[10]["summary"] == "Going well."
    assert reads[11] == {"subject": "Hi", "body": "Hello Sam", "sent": False}

    writes = ai.tool_results(2)
    refused = writes.pop()  # nobody had read that email yet
    assert refused["sent"] is False and mailer.outbox == []
    assert all("error" not in result for result in writes), writes

    ai.script = [
        calls(("send_email", {"contact_id": contact_id, "subject": "Hi", "body": "Hello Sam"})),
        says("Sent."),
    ]
    conversation = response.json()["conversation"]["id"]
    confirmed = await client.post(
        f"{URL}/{conversation}/messages", json=message("Yes, send it"), headers=admin_headers
    )
    actions = response.json()["messages"][1]["actions"]
    actions += confirmed.json()["messages"][1]["actions"]
    assert [a["kind"] for a in actions] == [
        "updated",
        "completed",
        "updated",
        "created",
        "created",
        "created",
        "updated",
        "created",
        "updated",
        "moved",
        "scored",
        "sent",
    ]
    standalone = actions[4]
    assert standalone["label"] == "Task: Plan the week"
    assert standalone["link_entity"] is None  # no contact or deal to link to

    sam = (await client.get(f"/api/v1/contacts/{contact_id}", headers=admin_headers)).json()
    assert (sam["status"], sam["tags"], sam["ai_score"]) == ("prospect", ["vip", "hot"], 77)
    done = (await client.get(f"/api/v1/tasks/{task['id']}", headers=admin_headers)).json()
    assert (done["status"], done["priority"], done["due_date"]) == ("done", "high", "2030-01-01")
    won = (await client.get(f"/api/v1/deals/{deal['id']}", headers=admin_headers)).json()
    assert (won["stage"]["name"], won["value"]) == ("Won", 9000)
    globex = (await client.get(f"/api/v1/companies/{company['id']}", headers=admin_headers)).json()
    assert globex["industry"] == "Energy"
    planned = (
        await client.get("/api/v1/tasks", params={"search": "Plan"}, headers=admin_headers)
    ).json()
    assert planned["items"][0]["assignee"]["full_name"] == "Ada Admin"
    assert [m.to for m in mailer.outbox] == ["Sam <sam@globex.com>"]


async def test_assistant_tools_follow_the_role(
    client: AsyncClient,
    admin_headers: dict[str, str],
    super_admin_headers: dict[str, str],
    ai: ScriptedAI,
) -> None:
    ai.script = [
        calls(("list_automations", {}), ("create_admin", {"email": "x@y.com", "full_name": "X"})),
        says("Sorry."),
    ]
    await client.post(URL, json=message("Show automations"), headers=admin_headers)
    assert all("error" in result for result in ai.tool_results())

    ai.script = [calls(("create_contact", {"first_name": "Nope"})), says("Cannot.")]
    await client.post(URL, json=message("Add a contact"), headers=super_admin_headers)
    assert "error" in ai.tool_results()[0]


async def test_super_admin_assistant_manages_admins(
    client: AsyncClient, super_admin_headers: dict[str, str], ai: ScriptedAI
) -> None:
    ai.script = [
        calls(("create_admin", {"email": "newbie@example.com", "full_name": "Nina New"})),
        says("Created."),
    ]
    await client.post(
        URL, json=message("Add Nina as admin, newbie@example.com"), headers=super_admin_headers
    )
    created = ai.tool_results()[0]
    assert created["created_admin"]["email"] == "newbie@example.com"
    assert created["temporary_password"]

    ai.script = [
        calls(("set_admin_active", {"user_id": created["created_admin"]["id"], "active": False})),
        calls(("list_users", {})),
        says("Done."),
    ]
    await client.post(URL, json=message("Deactivate Nina New"), headers=super_admin_headers)
    users = ai.tool_results()[1]["users"]
    assert [(u["name"], u["active"]) for u in users if u["name"] == "Nina New"] == [
        ("Nina New", False)
    ]


async def test_assistant_only_sees_its_own_users_data(
    client: AsyncClient,
    admin_headers: dict[str, str],
    member_headers: dict[str, str],
    ai: ScriptedAI,
) -> None:
    await client.post("/api/v1/contacts", json={"first_name": "Ada's"}, headers=admin_headers)
    ai.script = [
        calls(("search_contacts", {"query": "Ada"}), ("list_users", {})),
        says("Nothing."),
    ]

    await client.post(URL, json=message("Find Ada's"), headers=member_headers)

    contacts, users = ai.tool_results()
    assert contacts["contacts"] == []
    assert [u["name"] for u in users["users"]] == ["Max Admin"]


async def test_tool_problems_go_back_to_the_model(
    client: AsyncClient, admin_headers: dict[str, str], ai: ScriptedAI
) -> None:
    missing = "01a13653-9da7-73cb-8d45-ed41bb1c5691"
    ai.script = [
        calls(
            ("delete_everything", {}),
            ("create_task", {"title": ""}),
            ("get_contact", {"contact_id": missing}),
            ("move_deal", {"deal_id": missing, "stage_name": "Nope"}),
            ("create_contact", {"first_name": "Ok"}),
        ),
        says("Some of that failed."),
    ]

    response = await client.post(URL, json=message("Break things"), headers=admin_headers)

    assert response.status_code == 201
    errors = [result.get("error", "") for result in ai.tool_results()]
    assert "Unknown tool" in errors[0]
    assert "Invalid arguments" in errors[1]
    assert errors[2] == "Contact not found"
    assert errors[3].startswith("Unknown stage. Use one of: Qualification")
    assert errors[4] == ""  # the session still works after the failed calls
    assert [a["entity"] for a in response.json()["messages"][1]["actions"]] == ["contact"]
    # The conversation itself survived the rollbacks.
    assert response.json()["conversation"]["message_count"] == 2


async def test_gives_up_after_max_steps(
    client: AsyncClient, admin_headers: dict[str, str], ai: ScriptedAI
) -> None:
    # An empty script makes the fake keep calling tools forever.
    response = await client.post(URL, json=message("Loop"), headers=admin_headers)

    assert response.status_code == 201
    assert "more steps" in response.json()["messages"][1]["content"]
    assert len(ai.requests) == MAX_STEPS


async def test_smart_capture_from_a_file(
    client: AsyncClient, admin_headers: dict[str, str], ai: ScriptedAI
) -> None:
    response = await client.post(
        "/api/v1/ai/extract-contact/file",
        files={"file": ("signature.txt", b"Dana Lee\nAcme", "text/plain")},
        headers=admin_headers,
    )

    assert response.status_code == 200, response.text
    assert response.json()["first_name"] == "Dana"
    assert response.json()["source_text"] == "Dana Lee\nAcme"

    unsupported = await client.post(
        "/api/v1/ai/extract-contact/file",
        files={"file": ("a.zip", b"PK", "application/zip")},
        headers=admin_headers,
    )
    assert unsupported.status_code == 400


async def test_task_questions_stay_within_the_users_own_tasks(
    client: AsyncClient,
    admin_headers: dict[str, str],
    member_headers: dict[str, str],
    ai: ScriptedAI,
) -> None:
    for title in ("Late one", "Late two"):
        await client.post(
            "/api/v1/tasks", json={"title": title, "due_date": "2020-01-01"}, headers=admin_headers
        )
    await client.post(
        "/api/v1/tasks",
        json={"title": "Max late", "due_date": "2020-01-01"},
        headers=member_headers,
    )
    ai.script = [
        calls(
            ("list_tasks", {"overdue_only": True}),
            ("list_tasks", {"assignee": "me"}),
            ("list_tasks", {"assignee": "nobody"}),
            ("get_dashboard_summary", {}),
        ),
        says("Two overdue tasks."),
    ]

    response = await client.post(URL, json=message("Any overdue tasks?"), headers=admin_headers)

    assert response.status_code == 201, response.text
    overdue, mine, unknown, dashboard = ai.tool_results(1)
    assert {t["title"] for t in overdue["tasks"]} == {"Late one", "Late two"}
    assert mine["total"] == 2
    assert "error" in unknown
    assert dashboard["overdue_tasks"] == 2
    assert len(dashboard["overdue_task_list"]) == 2


CARD = ("card.txt", b"Jane Doe\nCTO, Initech\njane@initech.io", "text/plain")
EMAIL = (
    "intro.eml",
    b"From: Bob <bob@globex.com>\nSubject: Intro\n\nLet's meet next week.",
    "message/rfc822",
)


async def test_attached_files_are_read_for_the_model(
    client: AsyncClient, admin_headers: dict[str, str], ai: ScriptedAI
) -> None:
    ai.script = [
        calls(("create_contact", {"first_name": "Jane", "email": "jane@initech.io"})),
        says("Added Jane Doe."),
        says("Bob wants to meet."),
    ]

    response = await client.post(
        f"{URL}/with-files",
        data={"content": "Add this person"},
        files=[("files", CARD), ("files", EMAIL)],
        headers=admin_headers,
    )

    assert response.status_code == 201, response.text
    question, answer = response.json()["messages"]
    assert question["content"] == "Add this person"
    assert question["attachments"] == [{"name": "card.txt"}, {"name": "intro.eml"}]
    assert answer["actions"][0]["label"] == "Contact: Jane"
    # The model got the text of each file, clearly delimited, after the user's words.
    system, user = ai.requests[0][:2]
    assert "[Attached file: name]" in system["content"]
    assert user["content"].startswith("Add this person\n\n[Attached file: card.txt]\nJane Doe")
    assert "[End of attached file: card.txt]" in user["content"]
    assert "Subject: Intro" in user["content"]
    assert "Let's meet next week." in user["content"]

    # A later message (plain JSON) still lets the model see the files.
    chat = response.json()["conversation"]["id"]
    later = await client.post(
        f"{URL}/{chat}/messages", json=message("What does Bob want?"), headers=admin_headers
    )
    assert later.status_code == 200
    assert "Let's meet next week." in ai.requests[-1][1]["content"]
    assert later.json()["messages"][0]["attachments"] == []
    detail = (await client.get(f"{URL}/{chat}", headers=admin_headers)).json()
    assert detail["messages"][0]["attachments"] == [{"name": "card.txt"}, {"name": "intro.eml"}]


async def test_files_without_text_and_with_page_context(
    client: AsyncClient, admin_headers: dict[str, str], ai: ScriptedAI
) -> None:
    ai.script = [says("A business card."), says("Logged.")]
    turn = await start(client, admin_headers)
    contact = (
        await client.post("/api/v1/contacts", json={"first_name": "Bob"}, headers=admin_headers)
    ).json()

    response = await client.post(
        f"{URL}/{turn['conversation']['id']}/messages/with-files",
        data={"context_type": "contact", "context_id": contact["id"]},
        files=[("files", EMAIL)],
        headers=admin_headers,
    )

    assert response.status_code == 200, response.text
    assert response.json()["messages"][0]["content"] == ""
    system, *_, user = ai.requests[-1]
    assert contact["id"] in system["content"]
    assert user["content"].startswith("[Attached file: intro.eml]")

    first = await client.post(f"{URL}/with-files", files=[("files", CARD)], headers=admin_headers)
    assert first.json()["conversation"]["title"] == "card.txt"


async def test_attachment_validation(
    client: AsyncClient, admin_headers: dict[str, str], ai: ScriptedAI
) -> None:
    too_many = await client.post(
        f"{URL}/with-files", files=[("files", CARD)] * 4, headers=admin_headers
    )
    assert too_many.status_code == 400
    unsupported = await client.post(
        f"{URL}/with-files",
        files=[("files", ("data.zip", b"PK", "application/zip"))],
        headers=admin_headers,
    )
    assert unsupported.status_code == 400
    assert unsupported.json()["detail"].startswith("data.zip: Unsupported file")
    no_files = await client.post(f"{URL}/with-files", data={"content": "Hi"}, headers=admin_headers)
    assert no_files.status_code == 422
    assert ai.requests == []
    assert (await client.get(URL, headers=admin_headers)).json()["total"] == 0


async def test_assistant_draws_charts_metrics_and_tables(
    client: AsyncClient, admin_headers: dict[str, str], ai: ScriptedAI
) -> None:
    contact = (
        await client.post("/api/v1/contacts", json={"first_name": "Sam"}, headers=admin_headers)
    ).json()
    ai.script = [
        calls(
            ("get_monthly_trend", {"metric": "new_contacts", "months": 3}),
            ("show_metrics", {"items": [{"label": "New contacts", "value": "1"}]}),
        ),
        calls(
            (
                "show_chart",
                {
                    "kind": "bar",
                    "title": "New contacts per month, last 3 months",
                    "categories": ["Aug", "Sep", "Oct"],
                    "series": [{"name": "Contacts", "values": [0, 0, 1]}],
                },
            ),
            (
                "show_table",
                {
                    "title": "Newest contacts",
                    "columns": ["Name", "Status"],
                    "rows": [["Sam", "lead"]],
                    "row_links": [{"entity": "contact", "id": contact["id"]}],
                },
            ),
        ),
        says("One new contact this month."),
    ]

    turn = await start(client, admin_headers, "How many contacts did I add lately?")

    trend = ai.tool_results(1)[0]
    assert trend["metric"] == "new_contacts"
    assert len(trend["months"]) == 3
    assert trend["months"][-1]["value"] == 1
    assert [m["value"] for m in trend["months"][:-1]] == [0, 0]

    reply = turn["messages"][1]
    assert [block["type"] for block in reply["blocks"]] == ["metrics", "chart", "table"]
    assert reply["blocks"][1]["series"][0]["values"] == [0, 0, 1]
    assert reply["blocks"][2]["row_links"][0]["id"] == contact["id"]

    detail = (await client.get(f"{URL}/{turn['conversation']['id']}", headers=admin_headers)).json()
    assert [b["type"] for b in detail["messages"][1]["blocks"]] == ["metrics", "chart", "table"]
    assert detail["messages"][0]["blocks"] == []


async def test_bad_blocks_go_back_to_the_model(
    client: AsyncClient, admin_headers: dict[str, str], ai: ScriptedAI
) -> None:
    ai.script = [
        calls(
            (
                "show_chart",
                {
                    "kind": "bar",
                    "title": "Mismatch",
                    "categories": ["A", "B"],
                    "series": [{"name": "S", "values": [1]}],
                },
            ),
            (
                "show_chart",
                {
                    "kind": "pie",
                    "title": "Negative",
                    "categories": ["A", "B"],
                    "series": [{"name": "S", "values": [1, -1]}],
                },
            ),
            ("show_table", {"title": "Ragged", "columns": ["A", "B"], "rows": [["only one"]]}),
        ),
        says("Could not draw that."),
    ]

    turn = await start(client, admin_headers, "Chart it")

    errors = ai.tool_results()
    assert all("Invalid arguments" in result["error"] for result in errors)
    assert turn["messages"][1]["blocks"] == []


async def test_super_admin_charts_across_admins(
    client: AsyncClient,
    admin_headers: dict[str, str],
    member_headers: dict[str, str],
    super_admin_headers: dict[str, str],
    ai: ScriptedAI,
) -> None:
    await client.post("/api/v1/contacts", json={"first_name": "A"}, headers=admin_headers)
    await client.post("/api/v1/contacts", json={"first_name": "B"}, headers=member_headers)
    ai.script = [
        calls(("get_monthly_trend", {"metric": "new_contacts", "months": 2})),
        says("Two."),
    ]

    await client.post(URL, json=message("Contacts per month"), headers=super_admin_headers)
    assert ai.tool_results()[0]["months"][-1]["value"] == 2

    ai.script = [calls(("get_monthly_trend", {"metric": "new_contacts"})), says("One.")]
    await client.post(URL, json=message("Contacts per month"), headers=admin_headers)
    assert ai.tool_results()[0]["months"][-1]["value"] == 1


async def test_monthly_trend_metrics(
    client: AsyncClient, admin_headers: dict[str, str], ai: ScriptedAI
) -> None:
    stages = (await client.get("/api/v1/pipeline/stages", headers=admin_headers)).json()
    won = next(s for s in stages if s["is_won"])
    deal = (
        await client.post(
            "/api/v1/deals", json={"title": "Big one", "value": 5000}, headers=admin_headers
        )
    ).json()
    await client.patch(
        f"/api/v1/deals/{deal['id']}", json={"stage_id": won["id"]}, headers=admin_headers
    )
    ai.script = [
        calls(
            ("get_monthly_trend", {"metric": "won_value", "months": 2}),
            ("get_monthly_trend", {"metric": "deals_won", "months": 2}),
            ("get_monthly_trend", {"metric": "new_deals", "months": 2}),
        ),
        says("Done."),
    ]

    await start(client, admin_headers, "Trends")

    value, count, created = ai.tool_results()
    assert value["months"][-1]["value"] == 5000
    assert count["months"][-1]["value"] == 1
    assert created["months"][-1]["value"] == 1
