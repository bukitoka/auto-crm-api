from datetime import date

from fastapi import APIRouter, HTTPException, status

from app.core.database import SessionDep
from app.modules.auth.dependencies import CurrentUser
from app.modules.dashboard.dependencies import DashboardServiceDep
from app.modules.dashboard.follow_ups import FollowUp, list_follow_ups
from app.modules.dashboard.schemas import DashboardSummary
from app.modules.dashboard.service import MAX_PERIOD_DAYS, period_bounds

router = APIRouter(prefix="/dashboard", tags=["dashboard"])


@router.get("/summary", response_model=DashboardSummary)
async def get_summary(
    service: DashboardServiceDep,
    user: CurrentUser,
    start: date | None = None,
    end: date | None = None,
):
    """`start` and `end` (UTC days, inclusive) pick the period; the last 30 days by default."""
    first, last = period_bounds(start, end)
    # The year floor keeps the period before this one a valid date.
    if first.year < 2000 or not 0 <= (last - first).days < MAX_PERIOD_DAYS:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            f"The period must run forwards and cover at most {MAX_PERIOD_DAYS} days.",
        )
    return await service.summary(user, first, last)


@router.get("/follow-ups", response_model=list[FollowUp])
async def get_follow_ups(session: SessionDep, _: CurrentUser):
    return await list_follow_ups(session)
