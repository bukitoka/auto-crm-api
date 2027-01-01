from datetime import UTC, date, datetime, time, timedelta

from sqlalchemy import Row
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.activities.models import ActivityType
from app.modules.activities.repository import ActivityRepository
from app.modules.activities.schemas import ActivityRead
from app.modules.contacts.models import ContactStatus
from app.modules.dashboard.repository import DashboardRepository, TrendMetric
from app.modules.dashboard.schemas import (
    ActivityTypeCount,
    DashboardSummary,
    DateRange,
    DayCount,
    LostReasonCount,
    MonthForecast,
    PeriodComparison,
    PreviousPeriod,
    PriorityCount,
    SalesTarget,
    StageSummary,
    StatusCount,
    TeamMemberStats,
    TrendBucket,
    TrendUnit,
)
from app.modules.deals.schemas import DealRead
from app.modules.tasks.models import TaskPriority
from app.modules.tasks.repository import TaskRepository
from app.modules.tasks.schemas import TaskRead
from app.modules.users.models import User
from app.shared.schemas import UserRef
from app.shared.utils import start_of_month_utc, today_utc, utc_now

RECENT_LIMIT = 10
DEFAULT_PERIOD_DAYS = 30
MAX_PERIOD_DAYS = 366
CLOSING_SOON_DAYS = 30
FORECAST_MONTHS = 6


def _add_months(day: date, months: int) -> date:
    """The first day of the month `months` after the month of `day`."""
    year, month = divmod(day.year * 12 + day.month - 1 + months, 12)
    return date(year, month + 1, 1)


def period_bounds(start: date | None, end: date | None) -> tuple[date, date]:
    """The first and last day to report on: the last 30 days unless told, never past today."""
    today = today_utc()
    end = min(end or today, today)
    start = min(start or end - timedelta(days=DEFAULT_PERIOD_DAYS - 1), today)
    return start, end


def _midnight(day: date) -> datetime:
    return datetime.combine(day, time.min, UTC)


def _buckets(start: date, end: date) -> tuple[TrendUnit, list[tuple[date, date]]]:
    """Split [start, end] into days, weeks or calendar months, as its length asks for.
    Each bucket is [first, after); the outer ones stop at the period's edges."""
    days = (end - start).days + 1
    unit: TrendUnit = "day" if days <= 31 else "week" if days <= 120 else "month"
    stop = end + timedelta(days=1)
    buckets = []
    first = start
    while first < stop:
        if unit == "month":
            after = _add_months(first, 1)
        else:
            after = first + timedelta(days=1 if unit == "day" else 7)
        buckets.append((first, min(after, stop)))
        first = after
    return unit, buckets


def _win_rate(closed: Row) -> float | None:
    total = closed.won_count + closed.lost_count
    return closed.won_count / total if total else None


def _average_won(closed: Row) -> float | None:
    return float(closed.won_value) / closed.won_count if closed.won_count else None


def _activity_counts(counts: dict[str, int]) -> list[ActivityTypeCount]:
    return [ActivityTypeCount(type=t, count=counts.get(t, 0)) for t in ActivityType]


def _lost_reasons(rows: list[Row]) -> list[LostReasonCount]:
    return [
        LostReasonCount(reason=row.reason, count=row.count, total_value=float(row.total_value))
        for row in rows
    ]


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

    async def trends(
        self,
        buckets: list[tuple[date, date]],
        window: tuple[datetime, datetime],
        shift: timedelta,
    ) -> list[TrendBucket]:
        """Totals per bucket, for the window `shift` before the buckets' own dates."""
        metrics: tuple[TrendMetric, ...] = (
            "won_value",
            "deals_won",
            "deals_lost",
            "new_contacts",
            "new_deals",
        )
        totals = {metric: await self.repo.daily_totals(metric, *window) for metric in metrics}
        rows = []
        for first, after in buckets:
            first, after = first - shift, after - shift
            days = [first + timedelta(days=i) for i in range((after - first).days)]
            rows.append(
                TrendBucket.model_validate(
                    {
                        "start": first,
                        "end": days[-1],
                        **{m: sum(totals[m].get(day, 0) for day in days) for m in metrics},
                    }
                )
            )
        return rows

    async def rolling_figures(self) -> tuple[float | None, float | None, dict[str, int]]:
        """(win rate, average won deal) of the last 90 days and activity counts of the last
        30, for the assistant, whatever period the dashboard is showing."""
        now = utc_now()
        closed = await self.repo.closed_deals_since(now - timedelta(days=90))
        activities = await self.repo.activities_by_type_since(now - timedelta(days=30))
        return _win_rate(closed), _average_won(closed), activities

    async def forecast(self, today: date) -> list[MonthForecast]:
        months = [_add_months(today, i) for i in range(FORECAST_MONTHS + 1)]
        totals = await self.repo.forecast_by_month(months[0], months[-1])
        rows = []
        for first in months[:-1]:
            key = f"{first.year}-{first.month:02d}"
            count, value = totals.get(key, (0, 0.0))
            rows.append(MonthForecast(month=key, deal_count=count, total_value=value))
        return rows

    async def activity_by_day(
        self, start: date, end: date, window: tuple[datetime, datetime]
    ) -> list[DayCount]:
        counts = await self.repo.activities_per_day_since(*window)
        return [
            DayCount(day=day, count=counts.get(day, 0))
            for day in (start + timedelta(days=i) for i in range((end - start).days + 1))
        ]

    async def summary(
        self, user: User, start: date | None = None, end: date | None = None
    ) -> DashboardSummary:
        today = today_utc()
        start, end = period_bounds(start, end)
        # Today is only part over, so the earlier window stops at the same time of day. The
        # current one runs to midnight: rows dated by the database's clock can be a moment
        # ahead of ours.
        shift = timedelta(days=(end - start).days + 1)
        window = (_midnight(start), _midnight(end + timedelta(days=1)))
        before = (window[0] - shift, min(window[1], utc_now()) - shift)
        unit, buckets = _buckets(start, end)

        closed = await self.repo.closed_deals_since(*window)
        closed_before = await self.repo.closed_deals_since(*before)
        stages = await self.repo.pipeline_by_stage()
        several = len({row.pipeline_name for row in stages}) > 1
        statuses = await self.repo.contacts_by_status()
        activity_types = await self.repo.activities_by_type_since(*window)
        closing_soon = await self.repo.open_deals_closing_between(
            today, today + timedelta(days=CLOSING_SOON_DAYS), limit=RECENT_LIMIT
        )
        team = await self.repo.leaderboard(
            window, before, only_id=None if user.is_super_admin else user.id
        )
        activities = await self.activities.list_recent(limit=RECENT_LIMIT)
        my_tasks = await self.tasks.list_open_for_assignee(user.id, limit=RECENT_LIMIT)
        priorities = await self.repo.open_tasks_by_priority()

        new_leads = await self.repo.contacts_created_since(*window)
        previous = PreviousPeriod(
            won_value=float(closed_before.won_value),
            deals_won=closed_before.won_count,
            deals_lost=closed_before.lost_count,
            new_leads=await self.repo.contacts_created_since(*before),
            win_rate=_win_rate(closed_before),
            average_deal_size=_average_won(closed_before),
            activities_by_type=_activity_counts(await self.repo.activities_by_type_since(*before)),
            trends=await self.trends(buckets, before, shift),
            lost_reasons=_lost_reasons(await self.repo.lost_reasons_since(*before)),
        )

        only_id = None if user.is_super_admin else user.id
        month = (start_of_month_utc(), utc_now() + timedelta(days=1))
        targets = [
            SalesTarget(
                user=UserRef.model_validate(row.User),
                target=float(row.User.monthly_target),
                won=float(row.period_won_value),
            )
            for row in await self.repo.leaderboard(month, month, only_id=only_id)
            if row.User.monthly_target
        ]

        return DashboardSummary(
            targets=targets,
            period=PeriodComparison(
                current=DateRange(start=start, end=end),
                previous=DateRange(start=start - shift, end=end - shift),
            ),
            open_pipeline_value=float(await self.repo.open_pipeline_value()),
            won_value=float(closed.won_value),
            deals_won=closed.won_count,
            deals_lost=closed.lost_count,
            win_rate=_win_rate(closed),
            average_deal_size=_average_won(closed),
            new_leads=new_leads,
            overdue_tasks=await self.tasks.count_overdue(),
            tasks_due_today=await self.repo.open_tasks_due_between(today, today),
            tasks_due_this_week=await self.repo.open_tasks_due_between(
                today, today + timedelta(days=6)
            ),
            pipeline_by_stage=[
                StageSummary(
                    stage_id=row.stage_id,
                    stage_name=(
                        f"{row.pipeline_name} · {row.stage_name}" if several else row.stage_name
                    ),
                    deal_count=row.deal_count,
                    total_value=float(row.total_value),
                )
                for row in stages
            ],
            contacts_by_status=[
                StatusCount(status=s, count=statuses.get(s, 0)) for s in ContactStatus
            ],
            activities_by_type=_activity_counts(activity_types),
            overdue_task_list=[
                TaskRead.model_validate(t)
                for t in await self.repo.overdue_tasks(today, limit=RECENT_LIMIT)
            ],
            deals_closing_soon=[DealRead.model_validate(d) for d in closing_soon],
            team=[
                TeamMemberStats(
                    user=UserRef.model_validate(row.User),
                    open_deals_value=float(row.open_deals_value),
                    won_value=float(row.period_won_value),
                    previous_won_value=float(row.previous_won_value),
                    open_tasks=row.open_tasks,
                )
                for row in team
            ],
            recent_activities=[ActivityRead.model_validate(a) for a in activities],
            my_tasks=[TaskRead.model_validate(t) for t in my_tasks],
            trend_unit=unit,
            trends=await self.trends(buckets, window, timedelta()),
            forecast=await self.forecast(today),
            activity_by_day=await self.activity_by_day(start, end, window),
            open_tasks_by_priority=[
                PriorityCount(priority=p, count=priorities.get(p, 0))
                for p in reversed(TaskPriority)
            ],
            lost_reasons=_lost_reasons(await self.repo.lost_reasons_since(*window)),
            previous=previous,
        )
