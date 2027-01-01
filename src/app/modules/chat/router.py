"""The team's side of live chat.

An admin sees conversations nobody has taken and their own. The super admin sees them all and,
unlike the rest of the CRM, may answer and hand them out here.
"""

import secrets
import uuid

from fastapi import APIRouter
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.access import SKIP_SCOPE
from app.core.database import SessionDep
from app.core.exceptions import BadRequestError, ConflictError, NotFoundError
from app.modules.auth.dependencies import CurrentUser, SuperAdminUser, WorkingUser
from app.modules.chat.models import ChatConversation, ChatMessage, ChatSettings
from app.modules.chat.schemas import (
    ConversationRead,
    ConversationUpdate,
    Reply,
    SettingsRead,
    SettingsWrite,
    Status,
    Teammate,
)
from app.modules.contacts.models import Contact
from app.modules.users.models import User
from app.modules.users.service import SERVICE_ACCOUNT_EMAIL
from app.shared.utils import utc_now

router = APIRouter(prefix="/chat", tags=["live chat"])

DEFAULTS = {"title": "Chat with us", "greeting": "Hi! How can we help?"}


async def _settings(session: AsyncSession) -> ChatSettings:
    settings = await session.scalar(select(ChatSettings))
    if settings is None:
        settings = ChatSettings(
            site_key=secrets.token_hex(12),
            enabled=False,
            language="en",
            allowed_domains=[],
            **DEFAULTS,
        )
        session.add(settings)
        await session.commit()
    return settings


def _visible(user: User):
    query = select(ChatConversation)
    if user.is_super_admin:
        return query
    return query.where(
        or_(ChatConversation.assignee_id.is_(None), ChatConversation.assignee_id == user.id)
    )


async def _get(
    session: AsyncSession, user: User, conversation_id: uuid.UUID, *, lock: bool = False
) -> ChatConversation:
    query = _visible(user).where(ChatConversation.id == conversation_id)
    if lock:  # two admins taking the same chat: the second one no longer sees it
        query = query.with_for_update(of=ChatConversation)
    conversation = await session.scalar(query.execution_options(populate_existing=True))
    if conversation is None:
        raise NotFoundError("Conversation not found")
    return conversation


def _read(conversation: ChatConversation, messages: list[ChatMessage]) -> ConversationRead:
    return ConversationRead.model_validate(
        {
            **{
                name: getattr(conversation, name)
                for name in (
                    "id",
                    "visitor_name",
                    "visitor_email",
                    "page_url",
                    "status",
                    "assignee_id",
                    "contact_id",
                    "unread",
                )
            },
            "assignee_name": conversation.assignee.full_name if conversation.assignee else None,
            "messages": [
                {
                    "id": m.id,
                    "sender": m.sender,
                    "body": m.body,
                    "author": m.author.full_name if m.author else None,
                    "sent_at": m.sent_at,
                }
                for m in messages
            ],
        }
    )


async def _full(session: AsyncSession, conversation: ChatConversation) -> ConversationRead:
    messages = await session.scalars(
        select(ChatMessage)
        .where(ChatMessage.conversation_id == conversation.id)
        .order_by(ChatMessage.sent_at)
    )
    return _read(conversation, list(messages))


async def _link_contact(session: AsyncSession, conversation: ChatConversation) -> None:
    """Point at the assignee's contact with the visitor's email, if they have one."""
    conversation.contact_id = None
    if conversation.assignee_id and conversation.visitor_email:
        conversation.contact_id = await session.scalar(
            select(Contact.id)
            .where(
                Contact.owner_id == conversation.assignee_id,
                func.lower(Contact.email) == conversation.visitor_email,
            )
            .execution_options(**{SKIP_SCOPE: True})  # filtered to the assignee just above
        )


@router.get("/settings", response_model=SettingsRead)
async def read_settings(session: SessionDep, _: CurrentUser):
    return SettingsRead.model_validate(await _settings(session), from_attributes=True)


@router.put("/settings", response_model=SettingsRead)
async def update_settings(data: SettingsWrite, session: SessionDep, _: SuperAdminUser):
    settings = await _settings(session)
    for name, value in data.model_dump().items():
        setattr(settings, name, value)
    await session.commit()
    return SettingsRead.model_validate(settings, from_attributes=True)


@router.get("/teammates", response_model=list[Teammate])
async def teammates(session: SessionDep, _: CurrentUser):
    """Who a conversation can be assigned to."""
    users = await session.scalars(
        select(User)
        .where(
            User.is_active.is_(True),
            User.is_super_admin.is_(False),
            User.email != SERVICE_ACCOUNT_EMAIL,
        )
        .order_by(User.full_name)
    )
    return [{"id": u.id, "full_name": u.full_name} for u in users]


@router.get("/conversations", response_model=list[ConversationRead])
async def list_conversations(
    session: SessionDep, user: CurrentUser, status: Status | None = None, unread: bool = False
):
    query = _visible(user).order_by(ChatConversation.last_message_at.desc()).limit(200)
    if status:
        query = query.where(ChatConversation.status == status)
    if unread:
        query = query.where(ChatConversation.unread > 0)
    conversations = list(await session.scalars(query))
    latest = await session.scalars(
        select(ChatMessage)
        .where(ChatMessage.conversation_id.in_([c.id for c in conversations]))
        .distinct(ChatMessage.conversation_id)
        .order_by(ChatMessage.conversation_id, ChatMessage.sent_at.desc())
    )
    last = {m.conversation_id: m for m in latest}
    return [_read(c, [last[c.id]] if c.id in last else []) for c in conversations]


@router.get("/conversations/{conversation_id}", response_model=ConversationRead)
async def get_conversation(conversation_id: uuid.UUID, session: SessionDep, user: CurrentUser):
    return await _full(session, await _get(session, user, conversation_id))


@router.post("/conversations/{conversation_id}/read", response_model=ConversationRead)
async def mark_read(conversation_id: uuid.UUID, session: SessionDep, user: WorkingUser):
    conversation = await _get(session, user, conversation_id)
    conversation.unread = 0
    await session.commit()
    return await _full(session, await _get(session, user, conversation_id))


@router.post("/conversations/{conversation_id}/messages", response_model=ConversationRead)
async def reply(conversation_id: uuid.UUID, data: Reply, session: SessionDep, user: CurrentUser):
    conversation = await _get(session, user, conversation_id, lock=True)
    now = utc_now()
    session.add(
        ChatMessage(
            conversation_id=conversation.id,
            sender="note" if data.note else "agent",
            body=data.message,
            author_id=user.id,
            sent_at=now,
        )
    )
    if not data.note:  # answering takes the conversation
        conversation.last_message_at = now
        conversation.status = "open"
        conversation.unread = 0
        # The super admin helping out doesn't take the chat away from the admins.
        if conversation.assignee_id is None and not user.is_super_admin:
            conversation.assignee_id = user.id
            await _link_contact(session, conversation)
    await session.commit()
    return await _full(session, await _get(session, user, conversation_id))


@router.patch("/conversations/{conversation_id}", response_model=ConversationRead)
async def update_conversation(
    conversation_id: uuid.UUID, data: ConversationUpdate, session: SessionDep, user: CurrentUser
):
    conversation = await _get(session, user, conversation_id, lock=True)
    if data.status:
        conversation.status = data.status
    if "assignee_id" in data.model_fields_set:
        if data.assignee_id:
            assignee = await session.get(User, data.assignee_id)
            if assignee is None or not assignee.is_active or assignee.is_super_admin:
                raise BadRequestError("Pick an active admin")
        conversation.assignee_id = data.assignee_id
        await _link_contact(session, conversation)
    await session.commit()
    # Read back without the visibility filter: handing it on may have taken it out of view.
    conversation = await session.get_one(ChatConversation, conversation_id, populate_existing=True)
    return await _full(session, conversation)


@router.post("/conversations/{conversation_id}/contact", response_model=ConversationRead)
async def add_contact(conversation_id: uuid.UUID, session: SessionDep, user: WorkingUser):
    """Save the visitor as the caller's contact."""
    conversation = await _get(session, user, conversation_id, lock=True)
    conversation.assignee_id = user.id
    await _link_contact(session, conversation)
    if conversation.contact_id is None:
        email = conversation.visitor_email
        if email and await session.scalar(
            select(Contact.id)
            .where(func.lower(Contact.email) == email)
            .execution_options(**{SKIP_SCOPE: True})  # contact emails are unique across admins
        ):
            raise ConflictError("Another admin already has a contact with this email")
        first, _, rest = conversation.visitor_name.partition(" ")
        contact = Contact(
            owner_id=user.id,
            first_name=first[:100],
            last_name=rest[:100] or None,
            email=email,
        )
        session.add(contact)
        await session.flush()
        conversation.contact_id = contact.id
    await session.commit()
    return await _full(session, await _get(session, user, conversation_id))
