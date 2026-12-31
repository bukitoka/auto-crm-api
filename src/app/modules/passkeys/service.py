"""Passkeys (WebAuthn): register them while signed in, then sign in without a password."""

import json
import uuid
from typing import Any
from urllib.parse import urlsplit

from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from webauthn import (
    generate_authentication_options,
    generate_registration_options,
    options_to_json,
    verify_authentication_response,
    verify_registration_response,
)
from webauthn.helpers import base64url_to_bytes, parse_client_data_json
from webauthn.helpers.exceptions import WebAuthnException
from webauthn.helpers.structs import (
    AuthenticatorSelectionCriteria,
    PublicKeyCredentialDescriptor,
    ResidentKeyRequirement,
    UserVerificationRequirement,
)

from app.core.config import settings
from app.core.exceptions import (
    AuthenticationError,
    BadRequestError,
    ConflictError,
    NotFoundError,
    PermissionDeniedError,
)
from app.core.rate_limit import account_limiter
from app.core.security import create_access_token, verify_password
from app.modules.auth.schemas import TokenResponse
from app.modules.passkeys import challenges
from app.modules.passkeys.models import Passkey
from app.modules.users.models import SERVICE_ACCOUNT_EMAIL, User
from app.shared.utils import utc_now

MAX_PASSKEYS = 10


def relying_party() -> tuple[str, str]:
    """(rp id, origin) of the web app: the only site a passkey works on."""
    url = urlsplit(settings.frontend_url)
    return url.hostname or "localhost", f"{url.scheme}://{url.netloc}"


def _challenge_of(credential: dict[str, Any]) -> bytes:
    try:
        data = base64url_to_bytes(credential["response"]["clientDataJSON"])
        return parse_client_data_json(data).challenge
    except (KeyError, TypeError, ValueError, WebAuthnException) as exc:
        raise BadRequestError("That passkey response is not valid") from exc


async def remove_passkeys(session: AsyncSession, user_id: uuid.UUID) -> None:
    """After a reset, whoever had the old password may have added one. Not committed."""
    await session.execute(delete(Passkey).where(Passkey.user_id == user_id))


class PasskeyService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def list_for(self, user: User) -> list[Passkey]:
        return list(
            await self.session.scalars(
                select(Passkey).where(Passkey.user_id == user.id).order_by(Passkey.created_at)
            )
        )

    async def registration_options(self, user: User, current_password: str) -> dict[str, Any]:
        if user.email == SERVICE_ACCOUNT_EMAIL:
            raise PermissionDeniedError("This action requires a personal account")
        account_limiter.check(user.email)
        if not verify_password(current_password, user.hashed_password):
            account_limiter.record(user.email)
            raise BadRequestError("Current password is incorrect")
        existing = await self.list_for(user)
        if len(existing) >= MAX_PASSKEYS:
            raise ConflictError(f"You can have up to {MAX_PASSKEYS} passkeys")
        rp_id, _ = relying_party()
        options = generate_registration_options(
            rp_id=rp_id,
            rp_name=settings.mail_from_name,
            user_id=user.id.bytes,
            user_name=user.email,
            user_display_name=user.full_name,
            authenticator_selection=AuthenticatorSelectionCriteria(
                resident_key=ResidentKeyRequirement.REQUIRED,
                user_verification=UserVerificationRequirement.REQUIRED,
            ),
            exclude_credentials=[
                PublicKeyCredentialDescriptor(id=item.credential_id) for item in existing
            ],
        )
        challenges.remember(options.challenge, user.id)
        return json.loads(options_to_json(options))

    async def register(self, user: User, name: str, credential: dict[str, Any]) -> Passkey:
        challenge = _challenge_of(credential)
        challenges.use(challenge, user.id)
        rp_id, origin = relying_party()
        try:
            verified = verify_registration_response(
                credential=credential,
                expected_challenge=challenge,
                expected_rp_id=rp_id,
                expected_origin=origin,
                require_user_verification=True,
            )
        except WebAuthnException as exc:
            raise BadRequestError("The passkey could not be verified") from exc
        count = await self.session.scalar(
            select(func.count()).select_from(Passkey).where(Passkey.user_id == user.id)
        )
        if (count or 0) >= MAX_PASSKEYS:
            raise ConflictError(f"You can have up to {MAX_PASSKEYS} passkeys")
        item = Passkey(
            user_id=user.id,
            name=name,
            credential_id=verified.credential_id,
            public_key=verified.credential_public_key,
            sign_count=verified.sign_count,
        )
        self.session.add(item)
        try:
            await self.session.commit()
        except IntegrityError as exc:
            await self.session.rollback()
            raise ConflictError("That passkey is already registered") from exc
        await self.session.refresh(item)
        return item

    async def remove(self, user: User, passkey_id: uuid.UUID) -> None:
        item = await self.session.scalar(
            select(Passkey).where(Passkey.id == passkey_id, Passkey.user_id == user.id)
        )
        if item is None:
            raise NotFoundError("Passkey not found")
        await self.session.delete(item)
        await self.session.commit()

    def login_options(self) -> dict[str, Any]:
        """No account is named: the device offers the passkeys it holds for this site."""
        rp_id, _ = relying_party()
        options = generate_authentication_options(
            rp_id=rp_id, user_verification=UserVerificationRequirement.REQUIRED
        )
        challenges.remember(options.challenge)
        return json.loads(options_to_json(options))

    async def login(self, credential: dict[str, Any]) -> TokenResponse:
        failed = AuthenticationError("That passkey did not work. Use your password instead")
        challenge = _challenge_of(credential)
        challenges.use(challenge)
        try:
            credential_id = base64url_to_bytes(credential["rawId"])
        except (KeyError, TypeError, ValueError) as exc:
            raise failed from exc
        item = await self.session.scalar(
            select(Passkey).where(Passkey.credential_id == credential_id).with_for_update()
        )
        user = await self.session.get(User, item.user_id) if item else None
        if item is None or user is None or not user.is_active:
            raise failed
        rp_id, origin = relying_party()
        try:
            verified = verify_authentication_response(
                credential=credential,
                expected_challenge=challenge,
                expected_rp_id=rp_id,
                expected_origin=origin,
                credential_public_key=item.public_key,
                credential_current_sign_count=item.sign_count,
                require_user_verification=True,
            )
        except WebAuthnException as exc:
            raise failed from exc
        item.sign_count = verified.new_sign_count
        item.last_used_at = utc_now()
        await self.session.commit()
        return TokenResponse(access_token=create_access_token(user.id, user.hashed_password))
