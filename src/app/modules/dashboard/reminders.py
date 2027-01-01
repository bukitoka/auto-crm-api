"""The daily email of what each admin still has to follow up.

Off unless DAILY_REMINDERS is set. Sent once a day per admin, after REMINDER_HOUR_UTC.
"""

import logging
from email.utils import formataddr

from sqlalchemy import or_, select

from app.core.access import Scope, set_scope
from app.core.config import settings
from app.core.database import SessionFactory
from app.core.email import Mail, get_mailer
from app.core.exceptions import EmailDeliveryError
from app.modules.dashboard.follow_ups import FollowUp, list_follow_ups
from app.modules.users.models import User
from app.modules.users.service import SERVICE_ACCOUNT_EMAIL
from app.shared.utils import utc_now

logger = logging.getLogger(__name__)

_HEADINGS = {
    "task": "Overdue tasks",
    "deal": "Deals closing soon without a next step",
    "lead": "Leads awaiting first contact",
}


def reminder_text(name: str, items: list[FollowUp]) -> str:
    lines = [f"Hi {name},", "", "Here is what needs a follow-up today."]
    for kind, heading in _HEADINGS.items():
        group = [item for item in items if item.kind == kind]
        if group:
            lines += ["", f"{heading} ({len(group)})"]
            lines += [f"- {item.title}" for item in group[:10]]
    lines += ["", f"Open your follow-ups: {settings.frontend_url}/follow-ups"]
    return "\n".join(lines)


async def send_due_reminders() -> int:
    """Email the admins who are due one; returns how many were sent."""
    now = utc_now()
    if not settings.daily_reminders or now.hour < settings.reminder_hour_utc:
        return 0
    today = now.date()
    async with SessionFactory() as session:
        due = (
            await session.scalars(
                select(User.id).where(
                    User.is_active.is_(True),
                    User.is_super_admin.is_(False),
                    User.email != SERVICE_ACCOUNT_EMAIL,
                    or_(User.reminded_on.is_(None), User.reminded_on < today),
                )
            )
        ).all()

    sent = 0
    for user_id in due:
        async with SessionFactory() as session:
            # The lock and the date keep a second API process from sending it again.
            user = await session.get(User, user_id, with_for_update={"skip_locked": True})
            if user is None or user.reminded_on == today:
                continue
            set_scope(session, Scope(owner_id=user.id))
            items = await list_follow_ups(session)
            if items:
                try:
                    await get_mailer().send(
                        Mail(
                            to=formataddr((user.full_name, user.email)),
                            subject=f"{len(items)} follow-ups waiting for you",
                            text=reminder_text(user.full_name, items),
                        )
                    )
                except EmailDeliveryError:
                    continue  # the next run tries again
                sent += 1
            user.reminded_on = today
            await session.commit()
    return sent
