import uuid
from datetime import datetime
from decimal import Decimal
from typing import Self

from pydantic import BaseModel, ConfigDict, EmailStr, Field, model_validator

from app.modules.users.models import UserRole
from app.shared.schemas import ImageUrl, ORMModel
from app.shared.validation import FullName, NewPassword, strong_password


class UserRead(ORMModel):
    id: uuid.UUID
    email: str
    full_name: str
    role: UserRole
    is_active: bool
    is_super_admin: bool
    avatar_url: ImageUrl = Field(default=None, validation_alias="avatar_key")
    monthly_target: float | None = None
    created_at: datetime
    updated_at: datetime


class AdminCreate(BaseModel):
    email: EmailStr
    password: NewPassword
    full_name: FullName

    @model_validator(mode="after")
    def password_is_not_personal(self) -> Self:
        strong_password(self.password, self.email, self.full_name)
        return self


class UserUpdate(BaseModel):
    """What the super admin can change on an admin account. `password` sets a new password."""

    full_name: FullName | None = None
    email: EmailStr | None = None
    password: NewPassword | None = None
    is_active: bool | None = None
    monthly_target: Decimal | None = Field(  # 0 removes the target
        default=None, ge=0, max_digits=14, decimal_places=2
    )


class ProfileUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    full_name: FullName


class PasswordChange(BaseModel):
    current_password: str = Field(min_length=1, max_length=128)
    password: NewPassword
