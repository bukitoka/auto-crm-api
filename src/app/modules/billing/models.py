import uuid
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import Date, ForeignKey, Numeric, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.modules.deals.models import Deal
from app.shared.models import Base, TimestampMixin, UUIDPrimaryKeyMixin


class BillingDocument(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A quote or an invoice for a deal. Whoever owns the deal owns it."""

    __tablename__ = "billing_documents"
    __table_args__ = (UniqueConstraint("kind", "year", "sequence"),)

    kind: Mapped[str] = mapped_column(String(10))  # quote | invoice
    year: Mapped[int]
    sequence: Mapped[int]
    deal_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("deals.id", ondelete="CASCADE"), index=True
    )
    status: Mapped[str] = mapped_column(String(10), default="draft")
    issued_on: Mapped[date] = mapped_column(Date)
    due_on: Mapped[date | None] = mapped_column(Date)  # a quote's expiry, an invoice's due date
    currency: Mapped[str] = mapped_column(String(3))
    items: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)  # amounts kept as strings
    tax_percent: Mapped[Decimal] = mapped_column(Numeric(5, 2), default=Decimal(0))
    notes: Mapped[str | None] = mapped_column(Text)

    deal: Mapped[Deal] = relationship(lazy="raise")
