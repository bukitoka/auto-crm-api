from typing import Any

from httpx import AsyncClient

API = "/api/v1/billing"


async def test_quote_to_invoice(
    client: AsyncClient, admin_headers: dict[str, str], member_headers: dict[str, str]
) -> None:
    deal = (
        await client.post("/api/v1/deals", json={"title": "Site"}, headers=admin_headers)
    ).json()
    body: dict[str, Any] = {
        "kind": "quote",
        "deal_id": deal["id"],
        "tax_percent": "11",
        "items": [{"description": "Design", "quantity": "3", "unit_price": "33.35"}],
    }
    assert (await client.post(API, json=body, headers=member_headers)).status_code == 404
    created = await client.post(API, json=body, headers=admin_headers)
    assert created.status_code == 201, created.text
    quote = created.json()
    assert (quote["subtotal"], quote["tax"], quote["total"]) == (100.05, 11.01, 111.06)
    assert quote["number"].startswith("Q-") and quote["number"].endswith("-0001")
    assert (await client.get(API, headers=member_headers)).json() == []

    one = f"{API}/{quote['id']}"
    assert (await client.post(f"{one}/invoice", headers=admin_headers)).status_code == 409
    wrong = await client.patch(one, json={"status": "paid"}, headers=admin_headers)
    assert wrong.status_code == 400
    await client.patch(one, json={"status": "accepted"}, headers=admin_headers)
    invoice = (await client.post(f"{one}/invoice", headers=admin_headers)).json()
    assert invoice["number"].startswith("INV-") and invoice["total"] == 111.06
    assert (await client.delete(one, headers=admin_headers)).status_code == 409
    gone = await client.delete(f"{API}/{invoice['id']}", headers=admin_headers)
    assert gone.status_code == 204
    listed = await client.get(f"{API}?deal_id={deal['id']}", headers=admin_headers)
    assert [d["number"] for d in listed.json()] == [quote["number"]]
