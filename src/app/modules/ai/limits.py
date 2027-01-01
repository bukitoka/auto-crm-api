import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.rate_limit import TooManyRequestsError
from app.modules.ai.models import AIRequest
from app.modules.users.models import User


async def use_daily_ai_request(session: AsyncSession, user_id: uuid.UUID) -> None:
    """Count one AI call against the user's last 24 hours, or refuse it. In the database,
    so a restart or a deploy does not hand out a fresh allowance."""
    limit = settings.ai_requests_per_day
    if limit <= 0:
        return
    # Locking the user makes parallel requests queue up instead of all passing the count.
    await session.execute(select(User.id).where(User.id == user_id).with_for_update())
    since = datetime.now(UTC) - timedelta(days=1)
    await session.execute(
        delete(AIRequest).where(AIRequest.user_id == user_id, AIRequest.created_at <= since)
    )
    used = await session.scalar(
        select(func.count()).select_from(AIRequest).where(AIRequest.user_id == user_id)
    )
    if (used or 0) >= limit:
        raise TooManyRequestsError("Daily AI limit reached. Try again later")
    session.add(AIRequest(user_id=user_id))
    await session.commit()
