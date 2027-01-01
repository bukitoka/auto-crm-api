import pytest
from httpx import AsyncClient

from app.core.config import settings
from app.core.rate_limit import ai_limiter
from app.shared.validation import strong_password
from tests.integration.conftest import PASSWORD

CONTACTS = "/api/v1/contacts"


@pytest.mark.parametrize(
    ("path", "body"),
    [
        (CONTACTS, {"first_name": "<script>alert(1)</script>"}),
        (CONTACTS, {"first_name": "Sam 😀"}),
        (CONTACTS, {"first_name": "Sam\u202egnp"}),
        (CONTACTS, {"first_name": "Sam", "phone": "call me"}),
        (CONTACTS, {"first_name": "Sam", "tags": ["x" * 41]}),
        ("/api/v1/companies", {"name": "Acme 🚀"}),
        ("/api/v1/companies", {"name": "Acme", "website": "javascript:alert(1)"}),
        ("/api/v1/companies", {"name": "Acme", "domain": "not a domain"}),
        ("/api/v1/companies", {"name": "Acme", "notes": "<img src=x onerror=alert(1)>"}),
        ("/api/v1/tasks", {"title": "Call\u0000"}),
        ("/api/v1/deals", {"title": "Big", "currency": "1$x"}),
    ],
)
async def test_unsafe_input_is_refused(
    client: AsyncClient, admin_headers: dict[str, str], path: str, body: dict
) -> None:
    response = await client.post(path, json=body, headers=admin_headers)

    assert response.status_code == 422, response.text


async def test_ordinary_input_is_accepted_and_tidied(
    client: AsyncClient, admin_headers: dict[str, str]
) -> None:
    contact = await client.post(
        CONTACTS,
        json={"first_name": "  Siti Nur'aini ", "last_name": "a/p Raj", "phone": "+62 (812) 34-5"},
        headers=admin_headers,
    )
    company = await client.post(
        "/api/v1/companies",
        json={"name": "AT&T", "website": "example.com", "notes": "Margin < 5% 👍\nJavaScript: yes"},
        headers=admin_headers,
    )

    assert contact.status_code == 201, contact.text
    assert contact.json()["first_name"] == "Siti Nur'aini"
    assert company.status_code == 201, company.text
    assert company.json()["website"] == "https://example.com"


@pytest.mark.parametrize(
    "target",
    ["http://169.254.169.254/latest", "http://metadata.google.internal/", "http://a:b@x.io"],
)
async def test_webhooks_cannot_target_cloud_metadata(
    client: AsyncClient, super_admin_headers: dict[str, str], target: str
) -> None:
    response = await client.post(
        "/api/v1/webhooks",
        json={"event": "deal.won", "target_url": target},
        headers=super_admin_headers,
    )

    assert response.status_code == 422, response.text


async def test_repeated_wrong_passwords_lock_the_account(
    client: AsyncClient, admin_headers: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "login_failures_per_account", 3)
    wrong = {"email": "Admin@Example.com", "password": "nope-123"}
    for _ in range(3):
        assert (await client.post("/api/v1/auth/login", json=wrong)).status_code == 401

    locked = await client.post(
        "/api/v1/auth/login", json={"email": "admin@example.com", "password": PASSWORD}
    )

    assert locked.status_code == 429


async def test_changing_the_password_signs_other_sessions_out(
    client: AsyncClient, admin_headers: dict[str, str]
) -> None:
    changed = await client.put(
        "/api/v1/users/me/password",
        json={"current_password": PASSWORD, "password": "another-pass-9"},
        headers=admin_headers,
    )
    assert changed.status_code == 200, changed.text
    fresh = {"Authorization": f"Bearer {changed.json()['access_token']}"}

    assert (await client.get("/api/v1/auth/me", headers=admin_headers)).status_code == 401
    assert (await client.get("/api/v1/auth/me", headers=fresh)).status_code == 200


async def test_ai_requests_are_limited_per_user(
    client: AsyncClient, admin_headers: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "ai_requests_per_minute", 1)
    body = {"contact_id": "01900000-0000-7000-8000-000000000000"}

    first = await client.post("/api/v1/ai/summarize", json=body, headers=admin_headers)
    second = await client.post("/api/v1/ai/summarize", json=body, headers=admin_headers)

    assert first.status_code != 429
    assert second.status_code == 429


async def test_ai_requests_are_limited_per_day(
    client: AsyncClient,
    admin_headers: dict[str, str],
    member_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(settings, "ai_requests_per_day", 2)
    body = {"contact_id": "01900000-0000-7000-8000-000000000000"}

    async def call(headers: dict[str, str]) -> int:
        return (await client.post("/api/v1/ai/summarize", json=body, headers=headers)).status_code

    assert await call(admin_headers) != 429
    assert await call(admin_headers) != 429
    ai_limiter.reset()  # what a restart forgets must not matter
    assert await call(admin_headers) == 429
    assert await call(member_headers) != 429


async def test_oversized_requests_are_refused(
    client: AsyncClient, admin_headers: dict[str, str], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "max_request_bytes", 10)

    response = await client.post(CONTACTS, json={"first_name": "Sam"}, headers=admin_headers)

    assert response.status_code == 413


async def test_records_cannot_link_to_another_admins_data(
    client: AsyncClient, admin_headers: dict[str, str], member_headers: dict[str, str]
) -> None:
    theirs = await client.post(CONTACTS, json={"first_name": "Ada"}, headers=admin_headers)
    contact_id = theirs.json()["id"]

    for path, body in [
        ("/api/v1/deals", {"title": "Sneaky", "contact_id": contact_id}),
        ("/api/v1/tasks", {"title": "Sneaky", "contact_id": contact_id}),
        ("/api/v1/activities", {"type": "note", "subject": "Hi", "contact_id": contact_id}),
    ]:
        response = await client.post(path, json=body, headers=member_headers)
        assert response.status_code == 404, (path, response.text)
    assert (await client.get(f"{CONTACTS}/{contact_id}", headers=member_headers)).status_code == 404


@pytest.mark.parametrize(("secret", "expected"), [("s" * 32, 401), ("wrong", 429)])
async def test_only_the_web_app_may_name_the_visitor(
    client: AsyncClient, monkeypatch: pytest.MonkeyPatch, secret: str, expected: int
) -> None:
    monkeypatch.setattr(settings, "web_proxy_secret", "s" * 32)
    monkeypatch.setattr(settings, "login_attempts_per_minute", 1)
    wrong = {"email": "nobody@example.com", "password": "nope-123"}

    for address in ("203.0.113.1", "203.0.113.2"):
        response = await client.post(
            "/api/v1/auth/login",
            json=wrong,
            headers={"X-Proxy-Secret": secret, "X-Client-IP": address},
        )

    assert response.status_code == expected


@pytest.mark.parametrize("password", ["password123", "admin12345", "newadmin2026"])
async def test_guessable_passwords_are_refused(
    client: AsyncClient, super_admin_headers: dict[str, str], password: str
) -> None:
    body = {"email": "newadmin@example.com", "password": password, "full_name": "New Admin"}

    response = await client.post("/api/v1/users", json=body, headers=super_admin_headers)

    assert response.status_code == 422, response.text


def test_a_password_made_of_your_own_details_is_refused() -> None:
    password = "zebrowski2026"

    assert strong_password(password) == password
    with pytest.raises(ValueError, match="too easy"):
        strong_password(password, "quillan@zebrowski.com", "Quillan Zebrowski")
