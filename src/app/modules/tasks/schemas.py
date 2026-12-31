import uuid
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, field_validator

from app.modules.tasks.models import TaskPriority, TaskStatus
from app.shared.schemas import ContactRef, DealRef, ORMModel, UserRef, reject_null
from app.shared.sorting import SortOrder
from app.shared.validation import Notes, Search, Title


class TaskCreate(BaseModel):
    title: Title
    description: Notes | None = None
    due_date: date | None = None
    priority: TaskPriority = TaskPriority.MEDIUM
    status: TaskStatus = TaskStatus.TODO
    assignee_id: uuid.UUID | None = None  # defaults to the current user
    contact_id: uuid.UUID | None = None
    deal_id: uuid.UUID | None = None


class TaskUpdate(BaseModel):
    title: Title | None = None
    description: Notes | None = None
    due_date: date | None = None
    priority: TaskPriority | None = None
    status: TaskStatus | None = None
    assignee_id: uuid.UUID | None = None
    contact_id: uuid.UUID | None = None
    deal_id: uuid.UUID | None = None

    _not_null = field_validator("title", "priority", "status")(reject_null)


class TaskFilters(BaseModel):
    search: Search | None = None
    status: TaskStatus | None = None
    assignee_id: uuid.UUID | None = None
    contact_id: uuid.UUID | None = None
    deal_id: uuid.UUID | None = None
    overdue: bool | None = None  # true: due before today and not done
    open: bool | None = None  # true: not done; false: done
    sort: Literal["title", "due_date", "priority", "status", "created_at"] | None = None
    order: SortOrder = SortOrder.ASC


class TaskRead(ORMModel):
    id: uuid.UUID
    title: str
    description: str | None
    due_date: date | None
    priority: TaskPriority
    status: TaskStatus
    completed_at: datetime | None
    assignee_id: uuid.UUID | None
    assignee: UserRef | None
    contact_id: uuid.UUID | None
    contact: ContactRef | None
    deal_id: uuid.UUID | None
    deal: DealRef | None
    created_by_id: uuid.UUID | None
    created_by: UserRef | None
    created_at: datetime
    updated_at: datetime
