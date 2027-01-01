"""Live chat from the widget on the user's own website."""

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, String, Text, func
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.modules.users.models import User
from app.shared.models import Base, TimestampMixin, UUIDPrimaryKeyMixin


class ChatSettings(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One row: how the widget looks and which websites may show it."""

    __tablename__ = "chat_settings"

    enabled: Mapped[bool] = mapped_column(default=False)
    site_key: Mapped[str] = mapped_column(String(32), unique=True)  # public, in the snippet
    title: Mapped[str] = mapped_column(String(60))
    greeting: Mapped[str] = mapped_column(String(300))
    language: Mapped[str] = mapped_column(String(2), default="en")
    allowed_domains: Mapped[list[str]] = mapped_column(JSONB, default=list)


class ChatConversation(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "chat_conversations"

    token_hash: Mapped[str] = mapped_column(String(64), unique=True)  # the visitor's key
    visitor_name: Mapped[str] = mapped_column(String(100))
    visitor_email: Mapped[str | None] = mapped_column(String(320))
    page_url: Mapped[str | None] = mapped_column(String(500))
    status: Mapped[str] = mapped_column(String(10), default="open")
    assignee_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    contact_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("contacts.id", ondelete="SET NULL")
    )
    unread: Mapped[int] = mapped_column(default=0)
    last_message_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )

    assignee: Mapped[User | None] = relationship(lazy="joined")


class ChatMessage(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "chat_messages"
    __table_args__ = (Index("ix_chat_messages_conversation", "conversation_id", "sent_at"),)

    conversation_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("chat_conversations.id", ondelete="CASCADE")
    )
    sender: Mapped[str] = mapped_column(String(10))  # visitor | agent | note
    body: Mapped[str] = mapped_column(Text)
    author_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    # Set in Python: messages written in one transaction still need an order.
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))

    author: Mapped[User | None] = relationship(lazy="joined")
