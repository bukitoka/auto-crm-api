import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Literal, Self

from pydantic import BaseModel, Field, field_validator, model_validator

from app.modules.deals.models import LostReason
from app.shared.bulk import BulkIds
from app.shared.schemas import CompanyRef, ContactRef, ORMModel, StageRef, UserRef, reject_null
from app.shared.sorting import SortOrder
from app.shared.validation import Currency, Search, Title

Money = Decimal  # input amounts; responses use float for frontend simplicity


class DealCreate(BaseModel):
    title: Title
    value: Money = Field(default=Decimal(0), ge=0, max_digits=14, decimal_places=2)
    currency: Currency = "USD"
    stage_id: uuid.UUID | None = None  # defaults to the first open stage
    contact_id: uuid.UUID | None = None
    company_id: uuid.UUID | None = None
    owner_id: uuid.UUID | None = None  # defaults to the current user
    expected_close_date: date | None = None


class DealUpdate(BaseModel):
    title: Title | None = None
    value: Money | None = Field(default=None, ge=0, max_digits=14, decimal_places=2)
    currency: Currency | None = None
    stage_id: uuid.UUID | None = None  # same effect (and events) as PATCH /deals/{id}/stage
    contact_id: uuid.UUID | None = None
    company_id: uuid.UUID | None = None
    owner_id: uuid.UUID | None = None
    expected_close_date: date | None = None
    lost_reason: LostReason | None = None  # kept only while the stage is a lost one

    _not_null = field_validator("title", "value", "currency", "stage_id")(reject_null)


class DealStageUpdate(BaseModel):
    stage_id: uuid.UUID
    lost_reason: LostReason | None = None


class DealBulk(BaseModel):
    ids: BulkIds
    action: Literal["delete", "move"]
    stage_id: uuid.UUID | None = None
    lost_reason: LostReason | None = None

    @model_validator(mode="after")
    def has_its_stage(self) -> Self:
        if self.action == "move" and self.stage_id is None:
            raise ValueError("Pick a stage")
        return self


class DealFilters(BaseModel):
    search: Search | None = None
    stage_id: uuid.UUID | None = None
    pipeline_id: uuid.UUID | None = None
    contact_id: uuid.UUID | None = None
    company_id: uuid.UUID | None = None
    owner_id: uuid.UUID | None = None
    sort: Literal["title", "value", "stage", "expected_close_date", "created_at"] | None = None
    order: SortOrder = SortOrder.ASC


class DealRead(ORMModel):
    id: uuid.UUID
    title: str
    value: float
    currency: str
    stage_id: uuid.UUID
    stage: StageRef
    contact_id: uuid.UUID | None
    contact: ContactRef | None
    company_id: uuid.UUID | None
    company: CompanyRef | None
    owner_id: uuid.UUID | None
    owner: UserRef | None
    expected_close_date: date | None
    closed_at: datetime | None
    lost_reason: LostReason | None
    created_at: datetime
    updated_at: datetime
