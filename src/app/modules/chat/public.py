"""What the widget calls. No sign-in: a visitor proves a conversation is theirs by its token."""

import hashlib
import secrets
import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Header, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import SessionDep
from app.core.exceptions import NotFoundError
from app.core.rate_limit import TooManyRequestsError, chat_message_limiter, chat_start_limiter
from app.modules.chat.models import ChatConversation, ChatMessage, ChatSettings
from app.modules.chat.schemas import Send, SettingsRead, Start, Started, VisitorThread
from app.shared.utils import utc_now

router = APIRouter(prefix="/chat/public/{site_key}", tags=["live chat widget"])

MAX_MESSAGES = 500  # per conversation
Token = Annotated[str, Header(alias="X-Chat-Token", max_length=100)]


async def _site(site_key: str, session: SessionDep) -> ChatSettings:
    settings = await session.scalar(
        select(ChatSettings).where(ChatSettings.site_key == site_key, ChatSettings.enabled)
    )
    if settings is None:
        raise NotFoundError("Chat is not available")
    return settings


Site = Annotated[ChatSettings, Depends(_site)]


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


async def _mine(session: AsyncSession, token: str) -> ChatConversation:
    conversation = await session.scalar(
        select(ChatConversation).where(ChatConversation.token_hash == _hash(token))
    )
    if conversation is None:
        raise NotFoundError("Conversation not found")
    return conversation


async def _thread(session: AsyncSession, conversation_id: uuid.UUID) -> list[dict[str, object]]:
    messages = await session.scalars(
        select(ChatMessage)
        .where(ChatMessage.conversation_id == conversation_id, ChatMessage.sender != "note")
        .order_by(ChatMessage.sent_at)
    )
    return [
        {
            "id": m.id,
            "from_visitor": m.sender == "visitor",
            "author": m.author.full_name.split()[0] if m.author else None,
            "body": m.body,
            "sent_at": m.sent_at,
        }
        for m in messages
    ]


def _visitor_message(conversation: ChatConversation, body: str) -> ChatMessage:
    now = utc_now()
    conversation.last_message_at = now
    conversation.status = "open"  # writing again reopens it
    conversation.unread += 1
    return ChatMessage(conversation_id=conversation.id, sender="visitor", body=body, sent_at=now)


@router.get("", response_model=SettingsRead)
async def site(settings: Site):
    return SettingsRead.model_validate(settings, from_attributes=True)


@router.post(
    "/conversations",
    response_model=Started,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(chat_start_limiter)],
)
async def start(data: Start, _: Site, session: SessionDep):
    token = secrets.token_urlsafe(32)
    conversation = ChatConversation(
        token_hash=_hash(token),
        visitor_name=data.name,
        visitor_email=data.email.lower() if data.email else None,
        page_url=data.page_url,
        unread=0,
    )
    session.add(conversation)
    await session.flush()
    session.add(_visitor_message(conversation, data.message))
    await session.commit()
    return {"token": token, "messages": await _thread(session, conversation.id)}


@router.get("/messages", response_model=VisitorThread)
async def read(token: Token, _: Site, session: SessionDep):
    conversation = await _mine(session, token)
    return {"messages": await _thread(session, conversation.id)}


@router.post("/messages", response_model=VisitorThread, status_code=status.HTTP_201_CREATED)
async def send(data: Send, token: Token, _: Site, session: SessionDep):
    conversation = await _mine(session, token)
    chat_message_limiter.check(str(conversation.id))
    count = await session.scalar(
        select(func.count(ChatMessage.id)).where(ChatMessage.conversation_id == conversation.id)
    )
    if (count or 0) >= MAX_MESSAGES:
        raise TooManyRequestsError("This conversation is full")
    chat_message_limiter.record(str(conversation.id))
    session.add(_visitor_message(conversation, data.message))
    await session.commit()
    return {"messages": await _thread(session, conversation.id)}
