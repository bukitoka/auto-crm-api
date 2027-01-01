from sqlalchemy import String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.shared.models import Base, TimestampMixin, UUIDPrimaryKeyMixin


class CustomField(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """An extra field the workspace tracks. Values live in each record's `custom` column."""

    __tablename__ = "custom_fields"

    entity: Mapped[str] = mapped_column(String(20), index=True)  # contact | company | deal
    label: Mapped[str] = mapped_column(String(50))
    type: Mapped[str] = mapped_column(String(20))  # text | number | date | select
    options: Mapped[list[str]] = mapped_column(JSONB, default=list)  # for select
