import uuid

from pydantic import BaseModel, EmailStr, Field

from app.shared.schemas import ORMModel
from app.shared.validation import RequiredBody, SafeLine, Title


class TemplateWrite(BaseModel):
    """`{first_name}` and `{name}` are replaced with the recipient's when it is used."""

    name: Title
    subject: Title
    body: RequiredBody


class TemplateRead(ORMModel):
    id: uuid.UUID
    name: str
    subject: str
    body: str


class EmailSendRequest(BaseModel):
    contact_id: uuid.UUID
    subject: Title
    body: RequiredBody
    deal_id: uuid.UUID | None = None  # optionally log the email on a deal too


class NotificationRequest(BaseModel):
    """An internal notice from an automation (n8n) to team members."""

    to: list[EmailStr] = Field(min_length=1, max_length=10)
    subject: SafeLine
    text: RequiredBody
