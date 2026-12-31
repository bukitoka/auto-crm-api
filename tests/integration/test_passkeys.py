import hashlib
import json
import secrets
from typing import Any

import cbor2
import pytest
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec
from httpx import AsyncClient
from webauthn.helpers import bytes_to_base64url as b64

from app.modules.passkeys.service import relying_party
from tests.integration.conftest import PASSWORD

MINE = "/api/v1/users/me/passkeys"
LOGIN = "/api/v1/auth/passkeys"


class SoftAuthenticator:
    """Just enough of a phone or security key: one P-256 credential."""

    def __init__(self) -> None:
        self.key = ec.generate_private_key(ec.SECP256R1())
        self.id = secrets.token_bytes(32)
        self.count = 0

    def _client_data(self, kind: str, options: dict, origin: str | None) -> bytes:
        return json.dumps(
            {
                "type": kind,
                "challenge": options["challenge"],
                "origin": origin or relying_party()[1],
            }
        ).encode()

    def _authenticator_data(self, flags: int) -> bytes:
        self.count += 1
        rp_hash = hashlib.sha256(relying_party()[0].encode()).digest()
        return rp_hash + bytes([flags]) + self.count.to_bytes(4, "big")

    def _credential(self, response: dict[str, str]) -> dict[str, Any]:
        return {
            "id": b64(self.id),
            "rawId": b64(self.id),
            "type": "public-key",
            "response": response,
        }

    def create(self, options: dict, origin: str | None = None) -> dict[str, Any]:
        point = self.key.public_key().public_numbers()
        cose = {
            1: 2,
            3: -7,
            -1: 1,
            -2: point.x.to_bytes(32, "big"),
            -3: point.y.to_bytes(32, "big"),
        }
        attested = bytes(16) + len(self.id).to_bytes(2, "big") + self.id + cbor2.dumps(cose)
        data = self._authenticator_data(0x45) + attested  # present, verified, has a key
        attestation = cbor2.dumps({"fmt": "none", "attStmt": {}, "authData": data})
        client = self._client_data("webauthn.create", options, origin)
        return self._credential(
            {"clientDataJSON": b64(client), "attestationObject": b64(attestation)}
        )

    def get(self, options: dict, origin: str | None = None, flags: int = 0x05) -> dict[str, Any]:
        client = self._client_data("webauthn.get", options, origin)
        data = self._authenticator_data(flags)
        signature = self.key.sign(data + hashlib.sha256(client).digest(), ec.ECDSA(hashes.SHA256()))
        return self._credential(
            {
                "clientDataJSON": b64(client),
                "authenticatorData": b64(data),
                "signature": b64(signature),
            }
        )


async def options_for(client: AsyncClient, headers: dict[str, str]) -> dict:
    response = await client.post(
        f"{MINE}/options", json={"current_password": PASSWORD}, headers=headers
    )
    assert response.status_code == 200, response.text
    return response.json()


async def register(client: AsyncClient, headers: dict[str, str]) -> SoftAuthenticator:
    device = SoftAuthenticator()
    credential = device.create(await options_for(client, headers))
    response = await client.post(
        MINE, json={"name": "My laptop", "credential": credential}, headers=headers
    )
    assert response.status_code == 201, response.text
    return device


async def sign_in(client: AsyncClient, device: SoftAuthenticator, **kwargs: Any):
    options = (await client.post(f"{LOGIN}/options")).json()
    return await client.post(f"{LOGIN}/login", json={"credential": device.get(options, **kwargs)})


async def test_register_sign_in_and_remove(
    client: AsyncClient, admin_headers: dict[str, str]
) -> None:
    device = await register(client, admin_headers)

    signed_in = await sign_in(client, device)

    assert signed_in.status_code == 200, signed_in.text
    headers = {"Authorization": f"Bearer {signed_in.json()['access_token']}"}
    me = await client.get("/api/v1/auth/me", headers=headers)
    assert me.json()["email"] == "admin@example.com"
    [item] = (await client.get(MINE, headers=headers)).json()
    assert item["name"] == "My laptop" and item["last_used_at"]

    assert (await client.delete(f"{MINE}/{item['id']}", headers=headers)).status_code == 204
    assert (await sign_in(client, device)).status_code == 401


@pytest.mark.parametrize(
    "tamper",
    [
        {"origin": "https://evil.example.com"},  # a look-alike site
        {"flags": 0x01},  # no fingerprint, face or PIN
    ],
)
async def test_a_forged_sign_in_is_refused(
    client: AsyncClient, admin_headers: dict[str, str], tamper: dict
) -> None:
    device = await register(client, admin_headers)

    assert (await sign_in(client, device, **tamper)).status_code == 401


async def test_a_sign_in_cannot_be_replayed(
    client: AsyncClient, admin_headers: dict[str, str]
) -> None:
    device = await register(client, admin_headers)
    options = (await client.post(f"{LOGIN}/options")).json()
    body = {"credential": device.get(options)}

    assert (await client.post(f"{LOGIN}/login", json=body)).status_code == 200
    assert (await client.post(f"{LOGIN}/login", json=body)).status_code == 400


async def test_adding_a_passkey_needs_the_password_and_your_own_challenge(
    client: AsyncClient, admin_headers: dict[str, str], member_headers: dict[str, str]
) -> None:
    wrong = await client.post(
        f"{MINE}/options", json={"current_password": "nope"}, headers=admin_headers
    )
    assert wrong.status_code == 400

    credential = SoftAuthenticator().create(await options_for(client, admin_headers))
    stolen = await client.post(
        MINE, json={"name": "Theirs", "credential": credential}, headers=member_headers
    )
    assert stolen.status_code == 400


async def test_another_user_cannot_remove_your_passkey(
    client: AsyncClient, admin_headers: dict[str, str], member_headers: dict[str, str]
) -> None:
    await register(client, admin_headers)
    [item] = (await client.get(MINE, headers=admin_headers)).json()

    response = await client.delete(f"{MINE}/{item['id']}", headers=member_headers)

    assert response.status_code == 404


async def test_an_admin_password_reset_removes_passkeys(
    client: AsyncClient, admin_headers: dict[str, str], super_admin_headers: dict[str, str]
) -> None:
    device = await register(client, admin_headers)
    me = (await client.get("/api/v1/auth/me", headers=admin_headers)).json()

    reset = await client.patch(
        f"/api/v1/users/{me['id']}",
        json={"password": "Kopi-tangga-hujan-9"},
        headers=super_admin_headers,
    )

    assert reset.status_code == 200, reset.text
    assert (await sign_in(client, device)).status_code == 401
