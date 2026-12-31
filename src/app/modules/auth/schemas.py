from typing import Self

from pydantic import BaseModel, EmailStr, Field, model_validator

from app.shared.validation import FullName, NewPassword, strong_password


class RegisterRequest(BaseModel):
    email: EmailStr
    password: NewPassword
    full_name: FullName

    @model_validator(mode="after")
    def password_is_not_personal(self) -> Self:
        strong_password(self.password, self.email, self.full_name)
        return self


class SetupStatus(BaseModel):
    needs_setup: bool  # true until the super admin exists


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(max_length=128)


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"


class ForgotPasswordRequest(BaseModel):
    email: EmailStr


class ResetPasswordRequest(BaseModel):
    token: str = Field(min_length=1, max_length=2000)
    password: NewPassword


class MessageResponse(BaseModel):
    detail: str
