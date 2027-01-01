import uuid
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Literal

from pydantic import BaseModel, Field

from app.shared.validation import RequiredBody, Title

Kind = Literal["quote", "invoice"]
Status = Literal["draft", "sent", "accepted", "declined", "paid", "void"]
STATUSES: dict[str, tuple[str, ...]] = {
    "quote": ("draft", "sent", "accepted", "declined"),
    "invoice": ("draft", "sent", "paid", "void"),
}


class LineItem(BaseModel):
    description: Title
    quantity: Decimal = Field(gt=0, max_digits=10, decimal_places=2)
    unit_price: Decimal = Field(ge=0, max_digits=12, decimal_places=2)


def money(value: Decimal) -> Decimal:
    return value.quantize(Decimal("0.01"), ROUND_HALF_UP)


def totals(items: list[LineItem], tax_percent: Decimal) -> tuple[Decimal, Decimal, Decimal]:
    """(subtotal, tax, total); each line is rounded before they are added up."""
    subtotal = sum((money(i.quantity * i.unit_price) for i in items), Decimal(0))
    tax = money(subtotal * tax_percent / 100)
    return subtotal, tax, subtotal + tax


class DocumentCreate(BaseModel):
    kind: Kind
    deal_id: uuid.UUID
    items: list[LineItem] = Field(min_length=1, max_length=50)
    tax_percent: Decimal = Field(default=Decimal(0), ge=0, le=100, max_digits=5, decimal_places=2)
    due_on: date | None = None
    notes: RequiredBody | None = None


class StatusUpdate(BaseModel):
    status: Status


class ItemRead(BaseModel):
    description: str
    quantity: float
    unit_price: float


class DocumentRead(BaseModel):
    id: uuid.UUID
    kind: Kind
    number: str
    deal_id: uuid.UUID
    deal_title: str
    customer_name: str | None
    customer_email: str | None
    seller_name: str
    seller_details: str
    prepared_by: str | None
    status: Status
    issued_on: date
    due_on: date | None
    currency: str
    items: list[ItemRead]
    tax_percent: float
    subtotal: float
    tax: float
    total: float
    notes: str | None
    created_at: datetime
