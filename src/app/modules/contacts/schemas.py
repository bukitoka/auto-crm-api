import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, EmailStr, Field, field_validator

from app.modules.contacts.models import ContactStatus
from app.shared.schemas import CompanyRef, ImageUrl, ORMModel, UserRef, reject_null
from app.shared.sorting import SortOrder
from app.shared.validation import (
    JobTitle,
    OptionalPersonName,
    PersonName,
    Phone,
    Search,
    ShortLabel,
    Tags,
)


class ContactCreate(BaseModel):
    first_name: PersonName
    last_name: OptionalPersonName | None = None
    email: EmailStr | None = None
    phone: Phone | None = None
    job_title: JobTitle | None = None
    status: ContactStatus = ContactStatus.LEAD
    source: ShortLabel = "manual"
    tags: Tags = []
    company_id: uuid.UUID | None = None
    owner_id: uuid.UUID | None = None  # defaults to the current user


class ContactUpdate(BaseModel):
    first_name: PersonName | None = None
    last_name: OptionalPersonName | None = None
    email: EmailStr | None = None
    phone: Phone | None = None
    job_title: JobTitle | None = None
    status: ContactStatus | None = None
    source: ShortLabel | None = None
    tags: Tags | None = None
    company_id: uuid.UUID | None = None
    owner_id: uuid.UUID | None = None

    _not_null = field_validator("first_name", "status", "source", "tags")(reject_null)


class ContactFilters(BaseModel):
    search: Search | None = None
    status: ContactStatus | None = None
    company_id: uuid.UUID | None = None
    owner_id: uuid.UUID | None = None
    sort: Literal["name", "email", "status", "company", "ai_score", "created_at"] | None = None
    order: SortOrder = SortOrder.ASC


class ContactRead(ORMModel):
    id: uuid.UUID
    first_name: str
    last_name: str | None
    email: str | None
    phone: str | None
    job_title: str | None
    status: ContactStatus
    source: str
    tags: list[str]
    avatar_url: ImageUrl = Field(default=None, validation_alias="avatar_key")
    company_id: uuid.UUID | None
    company: CompanyRef | None
    owner_id: uuid.UUID | None
    owner: UserRef | None
    ai_score: int | None
    ai_summary: str | None
    ai_scored_at: datetime | None
    created_at: datetime
    updated_at: datetime
