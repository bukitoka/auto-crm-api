"""Runs the import again for everyone who asked to keep syncing."""

import logging
from datetime import timedelta
from typing import cast

import httpx
from cryptography.fernet import InvalidToken
from sqlalchemy import or_, select

from app.core.database import SessionFactory
from app.core.exceptions import ServiceUnavailableError
from app.modules.users.models import User
from app.modules.workspace_sync.models import SyncConnection
from app.modules.workspace_sync.providers import ProviderName, fetch_account, provider
from app.modules.workspace_sync.service import import_account
from app.modules.workspace_sync.tokens import seal, unseal
from app.shared.utils import utc_now

logger = logging.getLogger(__name__)

INTERVAL = timedelta(minutes=15)


async def sync_due_connections() -> int:
    """Import for every connection not synced lately; returns how many succeeded."""
    cutoff = utc_now() - INTERVAL
    async with SessionFactory() as session:
        due = (
            await session.scalars(
                select(SyncConnection.id)
                .join(User, User.id == SyncConnection.owner_id)
                .where(
                    User.is_active.is_(True),
                    User.is_super_admin.is_(False),
                    SyncConnection.failed.is_(False),
                    or_(
                        SyncConnection.last_synced_at.is_(None),
                        SyncConnection.last_synced_at < cutoff,
                    ),
                )
            )
        ).all()

    done = 0
    for connection_id in due:
        try:
            done += await _sync(connection_id)
        except Exception:
            logger.exception("Sync of connection %s failed", connection_id)
    return done


async def _sync(connection_id) -> bool:
    async with SessionFactory() as session:
        connection = await session.get(
            SyncConnection, connection_id, with_for_update={"skip_locked": True}
        )
        if connection is None:
            return False
        user = await session.get_one(User, connection.owner_id)
        name = cast(ProviderName, connection.provider)
        try:
            config = provider(name)
            async with httpx.AsyncClient(timeout=12) as client:
                tokens = await config.refresh(client, unseal(connection.refresh_token))
                client.headers["Authorization"] = f"Bearer {tokens.access}"
                account, events, mail = await fetch_account(client, name)
        except ServiceUnavailableError:
            return False  # the provider is no longer configured
        except (httpx.HTTPError, KeyError, TypeError, ValueError, InvalidToken) as exc:
            # A refused token won't start working again; anything else is retried.
            refused = isinstance(exc, InvalidToken) or (
                isinstance(exc, httpx.HTTPStatusError) and exc.response.status_code in (400, 401)
            )
            connection.failed = refused
            connection.last_synced_at = utc_now()
            await session.commit()
            return False
        if tokens.refresh:
            connection.refresh_token = seal(tokens.refresh)
        connection.last_synced_at = utc_now()
        await import_account(session, user, name, account, events, mail)  # commits
        return True
