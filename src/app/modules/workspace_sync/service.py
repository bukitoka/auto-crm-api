import hashlib

from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.activities.models import Activity, ActivityType
from app.modules.calendar.models import CalendarEvent
from app.modules.contacts.models import Contact
from app.modules.users.models import User
from app.modules.workspace_sync.models import SyncImport
from app.modules.workspace_sync.providers import ExternalEvent, ExternalMail, ProviderName
from app.shared.utils import utc_now


class SyncResult(BaseModel):
    events_added: int = 0
    events_updated: int = 0
    emails_logged: int = 0


async def import_account(
    session: AsyncSession,
    user: User,
    name: ProviderName,
    account: str,
    events: list[ExternalEvent],
    mail: list[ExternalMail],
) -> SyncResult:
    prefix = f"{user.id}:{name}:{account}"
    await session.execute(select(func.pg_advisory_xact_lock(func.hashtext(prefix))))
    result = SyncResult()
    addresses = {
        address.lower()
        for address in [
            *(email.sender for email in mail),
            *(email for event in events for email in event.attendees),
        ]
        if address
    }
    contacts = dict(
        (
            await session.execute(
                select(func.lower(Contact.email), Contact.id).where(
                    Contact.owner_id == user.id, func.lower(Contact.email).in_(addresses)
                )
            )
        ).all()
    )
    sources = {
        (kind, obj.id): hashlib.sha256(f"{prefix}:{kind}:{obj.id}".encode()).hexdigest()
        for kind, items in (("event", events), ("mail", mail))
        for obj in items
    }
    rows = await session.scalars(
        select(SyncImport).where(
            SyncImport.owner_id == user.id, SyncImport.source_key.in_(sources.values())
        )
    )
    imported = {item.source_key: item for item in rows}
    now = utc_now()
    for event in events:
        if event.starts < now or event.ends <= event.starts:
            continue
        key = sources["event", event.id]
        previous = imported.get(key)
        if previous:
            stored = (
                await session.get(CalendarEvent, previous.event_id) if previous.event_id else None
            )
            if stored and (stored.title, stored.starts_at, stored.ends_at) != (
                event.title[:200],
                event.starts,
                event.ends,
            ):
                stored.title, stored.starts_at, stored.ends_at = (
                    event.title[:200],
                    event.starts,
                    event.ends,
                )
                result.events_updated += 1
            continue
        contact_id = next(
            (contacts[email.lower()] for email in event.attendees if email.lower() in contacts),
            None,
        )
        stored = CalendarEvent(
            owner_id=user.id,
            contact_id=contact_id,
            title=event.title[:200],
            starts_at=event.starts,
            ends_at=event.ends,
        )
        session.add(stored)
        await session.flush()
        item = SyncImport(owner_id=user.id, source_key=key, event_id=stored.id)
        session.add(item)
        imported[key] = item
        result.events_added += 1
    for email in mail:
        key = sources["mail", email.id]
        contact_id = contacts.get(email.sender.lower())
        if key in imported or contact_id is None:
            continue
        session.add(
            Activity(
                type=ActivityType.EMAIL,
                subject=(email.subject or "Email received")[:200],
                occurred_at=email.received,
                contact_id=contact_id,
                created_by_id=user.id,
            )
        )
        item = SyncImport(owner_id=user.id, source_key=key)
        session.add(item)
        imported[key] = item
        result.emails_logged += 1
    await session.commit()
    return result
