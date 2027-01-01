import uuid

from sqlalchemy import ForeignKey
from sqlalchemy.orm import Mapped, mapped_column

from app.shared.models import Base, TimestampMixin, UUIDPrimaryKeyMixin


class AIRequest(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """One AI call by a user, kept for a day to enforce the daily limit."""

    __tablename__ = "ai_requests"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
