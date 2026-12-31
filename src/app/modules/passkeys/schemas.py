import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from app.shared.schemas import ORMModel
from app.shared.validation import ShortLabel


class PasskeyRead(ORMModel):
    id: uuid.UUID
    name: str
    created_at: datetime
    last_used_at: datetime | None


class PasskeyOptionsRequest(BaseModel):
    """Adding a passkey needs the password, so a borrowed session cannot keep access."""

    current_password: str = Field(min_length=1, max_length=128)


class PasskeyRegistration(BaseModel):
    name: ShortLabel = Field(min_length=1)
    credential: dict[str, Any]  # the browser's PublicKeyCredential.toJSON()


class PasskeyLogin(BaseModel):
    credential: dict[str, Any]
