import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator

from app.shared.schemas import ImageUrl, ORMModel, UserRef, reject_null
from app.shared.sorting import SortOrder
from app.shared.validation import CompanyName, Domain, Industry, Notes, Search, ShortLabel, Website


class CompanyBase(BaseModel):
    name: CompanyName
    domain: Domain | None = None
    industry: Industry | None = None
    size: ShortLabel | None = None
    website: Website | None = None
    notes: Notes | None = None


class CompanyCreate(CompanyBase):
    owner_id: uuid.UUID | None = None  # defaults to the current user


class CompanyUpdate(BaseModel):
    name: CompanyName | None = None
    domain: Domain | None = None
    industry: Industry | None = None
    size: ShortLabel | None = None
    website: Website | None = None
    notes: Notes | None = None
    owner_id: uuid.UUID | None = None

    _not_null = field_validator("name")(reject_null)


class CompanyFilters(BaseModel):
    search: Search | None = None
    industry: Search | None = None
    sort: Literal["name", "industry", "created_at"] | None = None
    order: SortOrder = SortOrder.ASC


class CompanyRead(ORMModel):
    id: uuid.UUID
    name: str
    domain: str | None
    industry: str | None
    size: str | None
    website: str | None
    notes: str | None
    logo_url: ImageUrl = Field(default=None, validation_alias="logo_key")
    owner_id: uuid.UUID | None
    owner: UserRef | None
    created_at: datetime
    updated_at: datetime
