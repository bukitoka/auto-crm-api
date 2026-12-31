import uuid
from typing import Annotated

from pydantic import BaseModel, EmailStr, Field

from app.shared.validation import (
    CompanyName,
    Notes,
    OptionalPersonName,
    PersonName,
    Phone,
    ShortLabel,
)


class LeadIntake(BaseModel):
    """A lead submitted by an external form (via n8n)."""

    first_name: PersonName
    last_name: OptionalPersonName | None = None
    email: EmailStr
    phone: Phone | None = None
    company_name: CompanyName | None = None
    message: Annotated[Notes, Field(max_length=5000)] | None = None
    owner_id: uuid.UUID | None = None  # the admin who should own the lead
    source: ShortLabel = "web_form"


class LeadRoutingSettings(BaseModel):
    enabled: bool = False
    response_hours: int = Field(default=24, ge=1, le=168)
