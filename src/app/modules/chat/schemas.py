import re
import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, EmailStr, Field, StringConstraints

from app.shared.validation import free_text, label

Status = Literal["open", "snoozed", "closed"]
Message = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=2000),
    AfterValidator(free_text),
]
Name = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=100),
    AfterValidator(label),
]
# Goes into a Content-Security-Policy header, so nothing but a host is let through.
_DOMAIN = re.compile(r"(\*\.)?([a-z0-9-]+\.)*[a-z0-9-]+(:\d{1,5})?")


def domain(value: str) -> str:
    host = re.sub(r"^https?://", "", value.strip().lower()).rstrip("/")
    if len(host) > 255 or not _DOMAIN.fullmatch(host):
        raise ValueError(f"'{value}' is not a website address, like example.com")
    return host


class SettingsWrite(BaseModel):
    enabled: bool
    title: Name = Field(max_length=60)
    greeting: Message = Field(max_length=300)
    language: Literal["en", "id"] = "en"
    allowed_domains: list[Annotated[str, AfterValidator(domain)]] = Field(max_length=20)


class SettingsRead(BaseModel):
    enabled: bool
    site_key: str
    title: str
    greeting: str
    language: str
    allowed_domains: list[str]


class Start(BaseModel):
    name: Name
    email: EmailStr | None = None
    message: Message
    page_url: str | None = Field(default=None, max_length=500, pattern=r"^https?://")


class Send(BaseModel):
    message: Message


class VisitorMessage(BaseModel):
    id: uuid.UUID
    from_visitor: bool
    author: str | None  # the admin's first name
    body: str
    sent_at: datetime


class VisitorThread(BaseModel):
    messages: list[VisitorMessage]


class Started(VisitorThread):
    token: str


class MessageRead(BaseModel):
    id: uuid.UUID
    sender: Literal["visitor", "agent", "note"]
    body: str
    author: str | None
    sent_at: datetime


class ConversationRead(BaseModel):
    id: uuid.UUID
    visitor_name: str
    visitor_email: str | None
    page_url: str | None
    status: Status
    assignee_id: uuid.UUID | None
    assignee_name: str | None
    contact_id: uuid.UUID | None
    unread: int
    messages: list[MessageRead]  # only the latest one in the list


class Reply(BaseModel):
    message: Message
    note: bool = False


class ConversationUpdate(BaseModel):
    status: Status | None = None
    assignee_id: uuid.UUID | None = None  # send null to hand it back


class Teammate(BaseModel):
    id: uuid.UUID
    full_name: str
