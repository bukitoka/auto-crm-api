import base64
import hashlib
import hmac
import secrets
from datetime import datetime, timedelta

import httpx
import jwt
from fastapi import APIRouter, status
from pydantic import BaseModel, Field
from sqlalchemy import delete, select

from app.core.config import settings
from app.core.database import SessionDep
from app.core.exceptions import BadRequestError
from app.modules.auth.dependencies import WorkingUser
from app.modules.workspace_sync.models import SyncConnection
from app.modules.workspace_sync.providers import (
    ProviderName,
    enabled_providers,
    fetch_account,
    provider,
)
from app.modules.workspace_sync.service import SyncResult, import_account
from app.modules.workspace_sync.tokens import seal
from app.shared.utils import utc_now

router = APIRouter(prefix="/workspace-sync", tags=["workspace sync"])


def _base64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _verifier(state: str) -> str:
    return _base64(
        hmac.digest(settings.jwt_secret_key.encode(), f"sync-pkce:{state}".encode(), "sha256")
    )


class SyncCallback(BaseModel):
    code: str = Field(min_length=1, max_length=2048)
    state: str = Field(min_length=1, max_length=2048)


class ConnectionRead(BaseModel):
    provider: ProviderName
    last_synced_at: datetime | None
    failed: bool


@router.get("/providers", response_model=list[ProviderName])
async def providers_list(_: WorkingUser):
    return enabled_providers()


@router.post("/{name}/start")
async def start_sync(name: ProviderName, user: WorkingUser, keep: bool = False) -> dict[str, str]:
    config = provider(name)
    state = jwt.encode(
        {
            "sub": str(user.id),
            "purpose": "workspace-sync",
            "provider": name,
            "nonce": secrets.token_urlsafe(16),
            "keep": keep,
            "exp": utc_now() + timedelta(minutes=10),
        },
        settings.jwt_secret_key,
        algorithm=settings.jwt_algorithm,
    )
    return {
        "url": config.authorization_url(
            state, _base64(hashlib.sha256(_verifier(state).encode()).digest()), offline=keep
        )
    }


@router.post("/{name}/complete", response_model=SyncResult)
async def complete_sync(
    name: ProviderName, data: SyncCallback, user: WorkingUser, session: SessionDep
):
    try:
        state = jwt.decode(data.state, settings.jwt_secret_key, algorithms=[settings.jwt_algorithm])
    except jwt.PyJWTError as exc:
        raise BadRequestError("This sync session expired. Start again from Settings.") from exc
    if (state.get("purpose"), state.get("provider"), state.get("sub")) != (
        "workspace-sync",
        name,
        str(user.id),
    ):
        raise BadRequestError("Invalid sync session")
    config = provider(name)
    try:
        async with httpx.AsyncClient(timeout=12) as client:
            tokens = await config.exchange(client, data.code, _verifier(data.state))
            client.headers["Authorization"] = f"Bearer {tokens.access}"
            account, events, mail = await fetch_account(client, name)
    except (httpx.HTTPError, KeyError, TypeError, ValueError) as exc:
        raise BadRequestError(
            "Could not read your provider account. Try connecting again."
        ) from exc
    if state.get("keep") and tokens.refresh:
        connection = await session.scalar(
            select(SyncConnection).where(
                SyncConnection.owner_id == user.id, SyncConnection.provider == name
            )
        )
        if connection is None:
            connection = SyncConnection(owner_id=user.id, provider=name)
            session.add(connection)
        connection.refresh_token = seal(tokens.refresh)
        connection.last_synced_at = utc_now()
        connection.failed = False
    return await import_account(session, user, name, account, events, mail)  # commits


@router.get("/connections", response_model=list[ConnectionRead])
async def list_connections(user: WorkingUser, session: SessionDep):
    rows = await session.scalars(select(SyncConnection).where(SyncConnection.owner_id == user.id))
    return [ConnectionRead.model_validate(row, from_attributes=True) for row in rows]


@router.delete("/connections/{name}", status_code=status.HTTP_204_NO_CONTENT)
async def disconnect(name: ProviderName, user: WorkingUser, session: SessionDep):
    await session.execute(
        delete(SyncConnection).where(
            SyncConnection.owner_id == user.id, SyncConnection.provider == name
        )
    )
    await session.commit()
