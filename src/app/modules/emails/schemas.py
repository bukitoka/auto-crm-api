import uuid

from pydantic import BaseModel, EmailStr, Field

from app.shared.validation import RequiredBody, SafeLine, Title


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
