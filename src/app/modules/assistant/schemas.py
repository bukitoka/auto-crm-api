import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, Field

from app.modules.assistant.blocks import AssistantBlock
from app.shared.schemas import ORMModel, UserRef
from app.shared.validation import Search, Title

EntityType = Literal["contact", "company", "deal", "task", "activity", "calendar_event"]


class AssistantAction(BaseModel):
    """Something the assistant changed in the CRM (shown as a link under its reply)."""

    kind: Literal["created", "updated", "completed", "logged", "moved", "sent", "scored"]
    entity: EntityType
    entity_id: uuid.UUID
    label: str
    # Where to look at it: the record itself, or the contact/deal a task or activity belongs to.
    link_entity: EntityType | None = None
    link_id: uuid.UUID | None = None


class AssistantReply(BaseModel):
    reply: str
    title: str | None = None
    summary: str | None = None
    actions: list[AssistantAction]
    blocks: list[AssistantBlock] = []


def _message_text(value: str) -> str:
    """Chat may quote code or emoji; only invisible control characters are refused."""
    if any(c < " " and c not in "\n\r\t" for c in value):
        raise ValueError("Remove the control characters")
    return value


MessageText = Annotated[str, Field(max_length=4000), AfterValidator(_message_text)]


class PageContext(BaseModel):
    """The record the user is looking at, so "this contact" / "this deal" work."""

    type: Literal["contact", "company", "deal", "meeting"]
    id: uuid.UUID


class MessageCreate(BaseModel):
    content: MessageText = Field(min_length=1)
    context: PageContext | None = None


MAX_ATTACHMENTS = 3


class AttachedFile(BaseModel):
    """A file sent with a message: its name, and the text read from it (for the model)."""

    name: str
    text: str


class MessageWithFiles(MessageCreate):
    """The multipart variant (built by the router): the text is optional when files come along."""

    content: MessageText = ""
    attachments: list[AttachedFile] = Field(min_length=1, max_length=MAX_ATTACHMENTS)


class ConversationUpdate(BaseModel):
    title: Title | None = None
    is_archived: bool | None = None


class ConversationFilters(BaseModel):
    search: Search | None = None
    archived: bool = False
    # "mine" (default) or, for the super admin, all admins' conversations (optionally one user's).
    scope: Literal["mine", "all"] = "mine"
    user_id: uuid.UUID | None = None


class BulkAction(BaseModel):
    """Archive, restore or delete many of your own conversations at once."""

    ids: list[uuid.UUID] = Field(min_length=1, max_length=200)
    action: Literal["archive", "unarchive", "delete"]


class AttachmentRead(BaseModel):
    name: str


class MessageRead(ORMModel):
    id: uuid.UUID
    role: Literal["user", "assistant"]
    content: str
    actions: list[AssistantAction]
    blocks: list[AssistantBlock]
    attachments: list[AttachmentRead]  # file names only; their text is kept for the model
    created_at: datetime


class ConversationRead(ORMModel):
    id: uuid.UUID
    title: str
    summary: str | None = None
    is_archived: bool
    message_count: int
    last_message_at: datetime
    user_id: uuid.UUID
    user: UserRef
    created_at: datetime
    updated_at: datetime


class ConversationDetail(ConversationRead):
    messages: list[MessageRead]


class ChatTurn(BaseModel):
    """Result of sending a message: the updated conversation and the two new messages."""

    conversation: ConversationRead
    messages: list[MessageRead]


class BulkResult(BaseModel):
    affected: int
