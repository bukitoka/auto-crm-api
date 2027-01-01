import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.shared.models import Base, TimestampMixin, UUIDPrimaryKeyMixin


class SyncImport(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "workspace_sync_imports"
    __table_args__ = (UniqueConstraint("owner_id", "source_key"),)

    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    source_key: Mapped[str] = mapped_column(String(64))
    event_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("calendar_events.id", ondelete="SET NULL")
    )


class SyncConnection(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """An admin's standing permission to import on a schedule."""

    __tablename__ = "sync_connections"
    __table_args__ = (UniqueConstraint("owner_id", "provider"),)

    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    provider: Mapped[str] = mapped_column(String(10))
    refresh_token: Mapped[str] = mapped_column(Text)  # encrypted, see tokens.py
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    failed: Mapped[bool] = mapped_column(default=False)
