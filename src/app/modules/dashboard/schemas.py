import uuid
from datetime import date
from typing import Literal

from pydantic import BaseModel

from app.modules.activities.models import ActivityType
from app.modules.activities.schemas import ActivityRead
from app.modules.contacts.models import ContactStatus
from app.modules.deals.models import LostReason
from app.modules.deals.schemas import DealRead
from app.modules.tasks.models import TaskPriority
from app.modules.tasks.schemas import TaskRead
from app.shared.schemas import UserRef


class StageSummary(BaseModel):
    stage_id: uuid.UUID
    stage_name: str
    deal_count: int
    total_value: float


class StatusCount(BaseModel):
    status: ContactStatus
    count: int


class ActivityTypeCount(BaseModel):
    type: ActivityType
    count: int


class TeamMemberStats(BaseModel):
    user: UserRef
    open_deals_value: float
    won_value: float  # won in the selected period
    previous_won_value: float
    open_tasks: int


class SalesTarget(BaseModel):
    """An admin's monthly target beside what they have won this month."""

    user: UserRef
    target: float
    won: float


class TrendBucket(BaseModel):
    """One day, week or month of a period."""

    start: date
    end: date  # inclusive
    won_value: float
    deals_won: int
    deals_lost: int
    new_contacts: int
    new_deals: int


class MonthForecast(BaseModel):
    month: str
    deal_count: int
    total_value: float


class DayCount(BaseModel):
    day: date
    count: int


class PriorityCount(BaseModel):
    priority: TaskPriority
    count: int


class DateRange(BaseModel):
    start: date
    end: date  # inclusive


class PeriodComparison(BaseModel):
    current: DateRange
    previous: DateRange  # equally long, just before `current`


TrendUnit = Literal["day", "week", "month"]


class LostReasonCount(BaseModel):
    reason: LostReason | None  # null: lost without a reason given
    count: int
    total_value: float


class PreviousPeriod(BaseModel):
    """The period figures of `DashboardSummary` for the equally long period before it."""

    won_value: float
    deals_won: int
    deals_lost: int
    new_leads: int
    win_rate: float | None
    average_deal_size: float | None
    activities_by_type: list[ActivityTypeCount]
    trends: list[TrendBucket]  # bucket for bucket beside the summary's `trends`
    lost_reasons: list[LostReasonCount]


class DashboardSummary(BaseModel):
    """Period figures cover `period.current` (UTC days); the rest are as of now."""

    period: PeriodComparison
    open_pipeline_value: float  # sum of deals in stages that are neither won nor lost
    won_value: float  # deals closed as won in the period
    deals_won: int
    deals_lost: int
    win_rate: float | None  # won / (won + lost) closed in the period; null if none closed
    average_deal_size: float | None  # mean value of deals won in the period
    new_leads: int  # contacts created in the period
    overdue_tasks: int  # open tasks due before today
    tasks_due_today: int  # open tasks
    tasks_due_this_week: int  # open tasks due today through the next 6 days
    pipeline_by_stage: list[StageSummary]  # every stage, in pipeline order
    contacts_by_status: list[StatusCount]  # every status, in lifecycle order
    activities_by_type: list[ActivityTypeCount]  # every activity type, in the period
    overdue_task_list: list[TaskRead]  # oldest due first (max 10)
    deals_closing_soon: list[DealRead]  # open deals expected to close in the next 30 days (max 10)
    team: list[TeamMemberStats]  # active admins, most won in the period first
    recent_activities: list[ActivityRead]  # latest 10
    my_tasks: list[TaskRead]  # current user's open tasks, soonest due first (max 10)
    trend_unit: TrendUnit
    trends: list[TrendBucket]  # the period split into days, weeks or months, oldest first
    forecast: list[MonthForecast]  # open deals by expected close month, this month onwards (6)
    activity_by_day: list[DayCount]  # every day of the period, oldest first
    open_tasks_by_priority: list[PriorityCount]  # every priority, highest first
    lost_reasons: list[LostReasonCount]  # deals lost in the period, most frequent first
    targets: list[SalesTarget]  # this calendar month, for admins who have a target
    previous: PreviousPeriod
