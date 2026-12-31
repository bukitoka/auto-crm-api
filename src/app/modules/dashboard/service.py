from datetime import date, timedelta

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.activities.models import ActivityType
from app.modules.activities.repository import ActivityRepository
from app.modules.activities.schemas import ActivityRead
from app.modules.contacts.models import ContactStatus
from app.modules.dashboard.repository import DashboardRepository, TrendMetric
from app.modules.dashboard.schemas import (
    ActivityTypeCount,
    DashboardSummary,
    DayCount,
    MonthForecast,
    MonthTrend,
    PriorityCount,
    StageSummary,
    StatusCount,
    TeamMemberStats,
)
from app.modules.deals.schemas import DealRead
from app.modules.tasks.models import TaskPriority
from app.modules.tasks.repository import TaskRepository
from app.modules.tasks.schemas import TaskRead
from app.modules.users.models import User
from app.shared.schemas import UserRef
from app.shared.utils import start_of_month_utc, today_utc, utc_now

RECENT_LIMIT = 10
WIN_RATE_DAYS = 90
ACTIVITY_DAYS = 30
CLOSING_SOON_DAYS = 30
TREND_MONTHS = 6
FORECAST_MONTHS = 6
HEATMAP_DAYS = 84


def _add_months(day: date, months: int) -> date:
    """The first day of the month `months` after the month of `day`."""
    year, month = divmod(day.year * 12 + day.month - 1 + months, 12)
    return date(year, month + 1, 1)


class DashboardService:
    def __init__(self, session: AsyncSession) -> None:
        self.repo = DashboardRepository(session)
        self.activities = ActivityRepository(session)
        self.tasks = TaskRepository(session)

    async def monthly_trend(self, metric: TrendMetric, months: int) -> list[tuple[str, float]]:
        """The last `months` calendar months, oldest first, zero where nothing happened."""
        current_month = start_of_month_utc()
        month_starts = []
        year, month = current_month.year, current_month.month
        for _ in range(months):
            month_starts.append(current_month.replace(year=year, month=month))
            if month == 1:
                year -= 1
                month = 12
            else:
                month -= 1
        month_starts.reverse()
        since = month_starts[0]
        totals = await self.repo.monthly_totals(metric, since)
        series = []
        for month_start in month_starts:
            month_key = f"{month_start.year}-{month_start.month:02d}"
            series.append((month_key, totals.get(month_key, 0.0)))
        return series

    async def monthly_trends(self) -> list[MonthTrend]:
        metrics: tuple[TrendMetric, ...] = (
            "won_value",
            "deals_won",
            "deals_lost",
            "new_contacts",
            "new_deals",
        )
        series = {metric: await self.monthly_trend(metric, TREND_MONTHS) for metric in metrics}
        return [
            MonthTrend.model_validate(
                {"month": month, **{metric: series[metric][i][1] for metric in metrics}}
            )
            for i, (month, _) in enumerate(series["won_value"])
        ]

    async def forecast(self, today: date) -> list[MonthForecast]:
        months = [_add_months(today, i) for i in range(FORECAST_MONTHS + 1)]
        totals = await self.repo.forecast_by_month(months[0], months[-1])
        rows = []
        for first in months[:-1]:
            key = f"{first.year}-{first.month:02d}"
            count, value = totals.get(key, (0, 0.0))
            rows.append(MonthForecast(month=key, deal_count=count, total_value=value))
        return rows

    async def activity_by_day(self, today: date) -> list[DayCount]:
        first = today - timedelta(days=HEATMAP_DAYS - 1)
        counts = await self.repo.activities_per_day_since(
            utc_now().replace(hour=0, minute=0, second=0, microsecond=0)
            - timedelta(days=HEATMAP_DAYS - 1)
        )
        return [
            DayCount(day=day, count=counts.get(day, 0))
            for day in (first + timedelta(days=i) for i in range(HEATMAP_DAYS))
        ]

    async def summary(self, user: User) -> DashboardSummary:
        month_start = start_of_month_utc()
        today = today_utc()
        month = await self.repo.closed_deals_since(month_start)
        recent = await self.repo.closed_deals_since(utc_now() - timedelta(days=WIN_RATE_DAYS))
        closed = recent.won_count + recent.lost_count
        stages = await self.repo.pipeline_by_stage()
        statuses = await self.repo.contacts_by_status()
        activity_types = await self.repo.activities_by_type_since(
            utc_now() - timedelta(days=ACTIVITY_DAYS)
        )
        closing_soon = await self.repo.open_deals_closing_between(
            today, today + timedelta(days=CLOSING_SOON_DAYS), limit=RECENT_LIMIT
        )
        team = await self.repo.leaderboard(
            month_start, only_id=None if user.is_super_admin else user.id
        )
        activities = await self.activities.list_recent(limit=RECENT_LIMIT)
        my_tasks = await self.tasks.list_open_for_assignee(user.id, limit=RECENT_LIMIT)

        priorities = await self.repo.open_tasks_by_priority()

        return DashboardSummary(
            open_pipeline_value=float(await self.repo.open_pipeline_value()),
            won_this_month_value=float(month.won_value),
            deals_won_this_month=month.won_count,
            deals_lost_this_month=month.lost_count,
            win_rate=recent.won_count / closed if closed else None,
            average_deal_size=(
                float(recent.won_value) / recent.won_count if recent.won_count else None
            ),
            new_leads_this_month=await self.repo.contacts_created_since(month_start),
            overdue_tasks=await self.tasks.count_overdue(),
            tasks_due_today=await self.repo.open_tasks_due_between(today, today),
            tasks_due_this_week=await self.repo.open_tasks_due_between(
                today, today + timedelta(days=6)
            ),
            pipeline_by_stage=[
                StageSummary(
                    stage_id=row.stage_id,
                    stage_name=row.stage_name,
                    deal_count=row.deal_count,
                    total_value=float(row.total_value),
                )
                for row in stages
            ],
            contacts_by_status=[
                StatusCount(status=s, count=statuses.get(s, 0)) for s in ContactStatus
            ],
            activities_last_30_days=[
                ActivityTypeCount(type=t, count=activity_types.get(t, 0)) for t in ActivityType
            ],
            overdue_task_list=[
                TaskRead.model_validate(t)
                for t in await self.repo.overdue_tasks(today, limit=RECENT_LIMIT)
            ],
            deals_closing_soon=[DealRead.model_validate(d) for d in closing_soon],
            team=[
                TeamMemberStats(
                    user=UserRef.model_validate(row.User),
                    open_deals_value=float(row.open_deals_value),
                    won_this_month_value=float(row.won_this_month_value),
                    open_tasks=row.open_tasks,
                )
                for row in team
            ],
            recent_activities=[ActivityRead.model_validate(a) for a in activities],
            my_tasks=[TaskRead.model_validate(t) for t in my_tasks],
            monthly_trends=await self.monthly_trends(),
            forecast=await self.forecast(today),
            activity_by_day=await self.activity_by_day(today),
            open_tasks_by_priority=[
                PriorityCount(priority=p, count=priorities.get(p, 0))
                for p in reversed(TaskPriority)
            ],
        )
