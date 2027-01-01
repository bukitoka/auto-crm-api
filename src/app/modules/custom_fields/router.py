"""Custom fields: the super admin defines them, admins fill them in on their own records."""

import uuid
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Literal, Self

from fastapi import APIRouter, status
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select

from app.core.database import SessionDep
from app.core.exceptions import BadRequestError, ConflictError, NotFoundError
from app.modules.auth.dependencies import CurrentUser, SuperAdminUser, WorkingUser
from app.modules.companies.models import Company
from app.modules.contacts.models import Contact
from app.modules.custom_fields.models import CustomField
from app.modules.deals.models import Deal
from app.shared.schemas import ORMModel
from app.shared.validation import ShortLabel

Entity = Literal["contact", "company", "deal"]
FieldType = Literal["text", "number", "date", "select"]
MODELS = {"contact": Contact, "company": Company, "deal": Deal}
MAX_FIELDS = 20  # per kind of record
MAX_VALUE = 500

router = APIRouter(prefix="/custom-fields", tags=["custom fields"])


class FieldCreate(BaseModel):
    entity: Entity
    label: ShortLabel = Field(min_length=1)
    type: FieldType = "text"
    options: list[ShortLabel] = Field(default_factory=list, max_length=30)

    @model_validator(mode="after")
    def select_needs_options(self) -> Self:
        self.options = list(dict.fromkeys(o for o in self.options if o))
        if self.type != "select":
            self.options = []
        elif not self.options:
            raise ValueError("Add at least one option")
        return self


class FieldRead(ORMModel):
    id: uuid.UUID
    entity: Entity
    label: str
    type: FieldType
    options: list[str]


class FieldValues(BaseModel):
    values: dict[uuid.UUID, str] = Field(max_length=MAX_FIELDS)  # "" clears a field


class RecordFields(BaseModel):
    fields: list[FieldRead]
    values: dict[str, str]


async def _fields(session: SessionDep, entity: str | None = None) -> list[CustomField]:
    query = select(CustomField).order_by(CustomField.entity, CustomField.created_at)
    if entity:
        query = query.where(CustomField.entity == entity)
    return list(await session.scalars(query))


async def _record(session: SessionDep, entity: Entity, record_id: uuid.UUID):
    model = MODELS[entity]
    record = await session.scalar(select(model).where(model.id == record_id))
    if record is None:
        raise NotFoundError("Record not found")
    return record


def _clean(field: CustomField, value: str) -> str:
    value = value.strip()
    if not value:
        return ""
    if len(value) > MAX_VALUE or any(ord(char) < 32 for char in value):
        raise BadRequestError(f"{field.label}: use up to {MAX_VALUE} characters on one line")
    try:
        if field.type == "number" and not Decimal(value).is_finite():
            raise ValueError
        if field.type == "date":
            date.fromisoformat(value)
    except (ValueError, InvalidOperation) as exc:
        raise BadRequestError(f"{field.label}: enter a valid {field.type}") from exc
    if field.type == "select" and value not in field.options:
        raise BadRequestError(f"{field.label}: pick one of the options")
    return value


@router.get("", response_model=list[FieldRead])
async def list_fields(session: SessionDep, _: CurrentUser):
    return await _fields(session)


@router.post("", response_model=FieldRead, status_code=status.HTTP_201_CREATED)
async def create_field(data: FieldCreate, session: SessionDep, _: SuperAdminUser):
    existing = await _fields(session, data.entity)
    if len(existing) >= MAX_FIELDS:
        raise ConflictError(f"You can add up to {MAX_FIELDS} fields here")
    if any(f.label.casefold() == data.label.casefold() for f in existing):
        raise ConflictError(f"A field named '{data.label}' already exists")
    field = CustomField(**data.model_dump())
    session.add(field)
    await session.commit()
    return field


@router.delete("/{field_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_field(field_id: uuid.UUID, session: SessionDep, _: SuperAdminUser):
    field = await session.get(CustomField, field_id)
    if field is None:
        raise NotFoundError("Field not found")
    await session.delete(field)  # stored values stay behind, unread
    await session.commit()


@router.get("/values/{entity}/{record_id}", response_model=RecordFields)
async def get_values(entity: Entity, record_id: uuid.UUID, session: SessionDep, _: CurrentUser):
    record = await _record(session, entity, record_id)
    fields = await _fields(session, entity)
    keys = {str(field.id) for field in fields}
    return {"fields": fields, "values": {k: v for k, v in record.custom.items() if k in keys}}


@router.put("/values/{entity}/{record_id}", response_model=RecordFields)
async def set_values(
    entity: Entity,
    record_id: uuid.UUID,
    data: FieldValues,
    session: SessionDep,
    user: WorkingUser,
):
    record = await _record(session, entity, record_id)
    fields = {field.id: field for field in await _fields(session, entity)}
    values = dict(record.custom)
    for field_id, value in data.values.items():
        if field_id not in fields:
            raise NotFoundError("Field not found")
        values[str(field_id)] = _clean(fields[field_id], value)
    record.custom = {k: v for k, v in values.items() if v}
    await session.commit()
    return await get_values(entity, record_id, session, user)
