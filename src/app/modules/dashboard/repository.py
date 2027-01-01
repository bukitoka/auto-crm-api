import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from sqlalchemy import Row, and_, case, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import joinedload

from app.modules.activities.models import Activity
from app.modules.contacts.models import Contact
from app.modules.deals.models import Deal
from app.modules.pipeline.models import Pipeline, PipelineStage
from app.modules.tasks.models import Task, TaskStatus
from app.modules.users.models import User
from app.modules.users.service import SERVICE_ACCOUNT_EMAIL

_IS_OPEN_STAGE = and_(PipelineStage.is_won.is_(False), PipelineStage.is_lost.is_(False))
_IS_OPEN_TASK = Task.status != TaskStatus.DONE

TrendMetric = Literal["won_value", "deals_won", "deals_lost", "new_contacts", "new_deals"]


def _within(column, since: datetime, until: datetime | None = None) -> list:
    """Conditions for `column` in [since, until); open-ended without `until`."""
    return [column >= since] if until is None else [column >= since, column < until]


def _metric_query(metric: TrendMetric) -> tuple:
    """(the column that dates a row, a query totalling `metric`)."""
    if metric == "new_contacts":
        return Contact.created_at, select(func.count()).select_from(Contact)
    if metric == "new_deals":
        return Deal.created_at, select(func.count()).select_from(Deal)
    total = func.coalesce(func.sum(Deal.value), 0) if metric == "won_value" else func.count()
    outcome = PipelineStage.is_lost if metric == "deals_lost" else PipelineStage.is_won
    query = select(total).select_from(Deal).join(Deal.stage).where(outcome.is_(True))
    return Deal.closed_at, query


class DashboardRepository:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def open_pipeline_value(self) -> Decimal:
        result = await self.session.scalar(
            select(func.coalesce(func.sum(Deal.value), 0)).join(Deal.stage).where(_IS_OPEN_STAGE)
        )
        return Decimal(result or 0)

    async def closed_deals_since(self, since: datetime, until: datetime | None = None) -> Row:
        """(won_count, lost_count, won_value) of deals closed in [since, until)."""
        result = await self.session.execute(
            select(
                func.count().filter(PipelineStage.is_won.is_(True)).label("won_count"),
                func.count().filter(PipelineStage.is_lost.is_(True)).label("lost_count"),
                func.coalesce(func.sum(Deal.value).filter(PipelineStage.is_won.is_(True)), 0).label(
                    "won_value"
                ),
            )
            .join(Deal.stage)
            .where(*_within(Deal.closed_at, since, until))
        )
        return result.one()

    async def lost_reasons_since(self, since: datetime, until: datetime | None = None) -> list[Row]:
        """(reason, count, total_value) of deals lost in [since, until), most frequent first."""
        result = await self.session.execute(
            select(
                Deal.lost_reason.label("reason"),
                func.count().label("count"),
                func.coalesce(func.sum(Deal.value), 0).label("total_value"),
            )
            .join(Deal.stage)
            .where(PipelineStage.is_lost.is_(True), *_within(Deal.closed_at, since, until))
            .group_by(Deal.lost_reason)
            .order_by(func.count().desc(), Deal.lost_reason)
        )
        return list(result.all())

    async def contacts_created_since(self, since: datetime, until: datetime | None = None) -> int:
        result = await self.session.scalar(
            select(func.count())
            .select_from(Contact)
            .where(*_within(Contact.created_at, since, until))
        )
        return result or 0

    async def contacts_by_status(self) -> dict[str, int]:
        result = await self.session.execute(
            select(Contact.status, func.count()).group_by(Contact.status)
        )
        return {status: count for status, count in result.all()}

    async def activities_by_type_since(
        self, since: datetime, until: datetime | None = None
    ) -> dict[str, int]:
        result = await self.session.execute(
            select(Activity.type, func.count())
            .where(*_within(Activity.occurred_at, since, until))
            .group_by(Activity.type)
        )
        return {type_: count for type_, count in result.all()}

    async def open_tasks_due_between(self, start: date, end: date) -> int:
        result = await self.session.scalar(
            select(func.count())
            .select_from(Task)
            .where(_IS_OPEN_TASK, Task.due_date >= start, Task.due_date <= end)
        )
        return result or 0

    async def overdue_tasks(self, today: date, limit: int) -> list[Task]:
        """Everyone's open tasks due before `today`, oldest first."""
        result = await self.session.execute(
            select(Task)
            .where(_IS_OPEN_TASK, Task.due_date < today)
            .options(
                joinedload(Task.assignee),
                joinedload(Task.created_by),
                joinedload(Task.contact),
                joinedload(Task.deal),
            )
            .order_by(Task.due_date, Task.created_at)
            .limit(limit)
        )
        return list(result.scalars())

    async def open_deals_closing_between(self, start: date, end: date, limit: int) -> list[Deal]:
        result = await self.session.execute(
            select(Deal)
            .join(Deal.stage)
            .where(_IS_OPEN_STAGE, Deal.expected_close_date.between(start, end))
            .options(
                joinedload(Deal.stage),
                joinedload(Deal.contact),
                joinedload(Deal.company),
                joinedload(Deal.owner),
            )
            .order_by(Deal.expected_close_date, Deal.value.desc())
            .limit(limit)
        )
        return list(result.scalars())

    async def leaderboard(
        self,
        current: tuple[datetime, datetime],
        previous: tuple[datetime, datetime],
        *,
        only_id: uuid.UUID | None = None,
    ) -> list[Row]:
        """Per active admin (or just `only_id`): (User, open value, won in the `current` and
        `previous` [since, until) windows, open tasks)."""
        deals = (
            select(
                Deal.owner_id,
                func.sum(case((_IS_OPEN_STAGE, Deal.value), else_=0)).label("open_value"),
                func.sum(
                    case(
                        (
                            and_(PipelineStage.is_won, *_within(Deal.closed_at, *current)),
                            Deal.value,
                        ),
                        else_=0,
                    )
                ).label("won_value"),
                func.sum(
                    case(
                        (
                            and_(PipelineStage.is_won, *_within(Deal.closed_at, *previous)),
                            Deal.value,
                        ),
                        else_=0,
                    )
                ).label("previous_won_value"),
            )
            .join(Deal.stage)
            .group_by(Deal.owner_id)
            .subquery()
        )
        tasks = (
            select(Task.assignee_id, func.count().label("open_tasks"))
            .where(_IS_OPEN_TASK)
            .group_by(Task.assignee_id)
            .subquery()
        )
        won_value = func.coalesce(deals.c.won_value, 0).label("period_won_value")
        open_value = func.coalesce(deals.c.open_value, 0).label("open_deals_value")
        previous_won_value = func.coalesce(deals.c.previous_won_value, 0).label(
            "previous_won_value"
        )
        people = (
            select(
                User,
                open_value,
                won_value,
                previous_won_value,
                func.coalesce(tasks.c.open_tasks, 0).label("open_tasks"),
            )
            .outerjoin(deals, deals.c.owner_id == User.id)
            .outerjoin(tasks, tasks.c.assignee_id == User.id)
            .where(
                User.is_active.is_(True),
                User.is_super_admin.is_(False),
                User.email != SERVICE_ACCOUNT_EMAIL,
            )
            .order_by(won_value.desc(), open_value.desc(), User.full_name)
        )
        if only_id is not None:
            people = people.where(User.id == only_id)
        result = await self.session.execute(people)
        return list(result.all())

    async def monthly_totals(self, metric: TrendMetric, since: datetime) -> dict[str, float]:
        """Totals per calendar month ("2026-10") from `since` on; months without data are absent."""
        when, query = _metric_query(metric)
        month = func.to_char(func.date_trunc("month", when), "YYYY-MM")
        result = await self.session.execute(
            query.add_columns(month.label("month")).where(when >= since).group_by(month)
        )
        return {row.month: float(row[0]) for row in result.all()}

    async def daily_totals(
        self, metric: TrendMetric, since: datetime, until: datetime
    ) -> dict[date, float]:
        """Totals per UTC day in [since, until); days without data are absent."""
        when, query = _metric_query(metric)
        day = func.date(func.timezone("UTC", when))
        result = await self.session.execute(
            query.add_columns(day.label("day")).where(*_within(when, since, until)).group_by(day)
        )
        return {row.day: float(row[0]) for row in result.all()}

    async def activities_per_day_since(
        self, since: datetime, until: datetime | None = None
    ) -> dict[date, int]:
        """Activities per UTC day; days without any are absent."""
        day = func.date(func.timezone("UTC", Activity.occurred_at))
        result = await self.session.execute(
            select(day.label("day"), func.count(Activity.id))
            .where(*_within(Activity.occurred_at, since, until))
            .group_by(day)
        )
        return {day_: count for day_, count in result.all()}

    async def open_tasks_by_priority(self) -> dict[str, int]:
        result = await self.session.execute(
            select(Task.priority, func.count(Task.id)).where(_IS_OPEN_TASK).group_by(Task.priority)
        )
        return {priority: count for priority, count in result.all()}

    async def forecast_by_month(self, start: date, end: date) -> dict[str, tuple[int, float]]:
        """Open deals expected to close in [start, end): month -> (count, value)."""
        month = func.to_char(Deal.expected_close_date, "YYYY-MM")
        result = await self.session.execute(
            select(month.label("month"), func.count(Deal.id), func.sum(Deal.value))
            .join(Deal.stage)
            .where(
                _IS_OPEN_STAGE, Deal.expected_close_date >= start, Deal.expected_close_date < end
            )
            .group_by(month)
        )
        return {key: (count, float(value or 0)) for key, count, value in result.all()}

    async def pipeline_by_stage(self) -> list[Row]:
        """One row per stage: (stage_id, stage_name, deal_count, total_value)."""
        query = (
            select(
                PipelineStage.id.label("stage_id"),
                PipelineStage.name.label("stage_name"),
                Pipeline.name.label("pipeline_name"),
                func.count(Deal.id).label("deal_count"),
                func.coalesce(func.sum(Deal.value), 0).label("total_value"),
            )
            .outerjoin(Deal, Deal.stage_id == PipelineStage.id)
            .join(Pipeline, Pipeline.id == PipelineStage.pipeline_id)
            .group_by(PipelineStage.id, Pipeline.id)
            .order_by(Pipeline.position, PipelineStage.position)
        )
        result = await self.session.execute(query)
        return list(result.all())
