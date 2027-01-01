import uuid
from datetime import datetime
from typing import Annotated

from pydantic import AfterValidator, AnyHttpUrl, BaseModel, field_validator

from app.core.events import Event
from app.shared.schemas import ORMModel, reject_null
from app.shared.validation import webhook_target


class WebhookCreate(BaseModel):
    event: Event
    target_url: Annotated[AnyHttpUrl, AfterValidator(webhook_target)]
    is_active: bool = True


class WebhookUpdate(BaseModel):
    event: Event | None = None
    target_url: Annotated[AnyHttpUrl | None, AfterValidator(webhook_target)] = None
    is_active: bool | None = None

    _not_null = field_validator("event", "target_url", "is_active")(reject_null)


class WebhookRead(ORMModel):
    id: uuid.UUID
    event: Event
    target_url: str
    is_active: bool
    created_at: datetime
    updated_at: datetime


class WebhookCreated(WebhookRead):
    """Only the create response carries the secret; it can't be read again."""

    secret: str  # used by the receiver to verify X-AutoCRM-Signature
