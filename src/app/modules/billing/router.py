"""Quotes and invoices. The web app prints them; the browser saves the print as a PDF."""

import uuid

from fastapi import APIRouter, status
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import contains_eager, joinedload

from app.core.config import settings
from app.core.database import SessionDep
from app.core.exceptions import BadRequestError, ConflictError, NotFoundError
from app.modules.auth.dependencies import CurrentUser, WorkingUser
from app.modules.billing.models import BillingDocument
from app.modules.billing.schemas import (
    STATUSES,
    DocumentCreate,
    DocumentRead,
    LineItem,
    StatusUpdate,
    totals,
)
from app.modules.deals.models import Deal
from app.shared.csv_files import contact_name
from app.shared.utils import today_utc

router = APIRouter(prefix="/billing", tags=["billing"])

PREFIX = {"quote": "Q", "invoice": "INV"}


def _query():
    # Joining the deal is what keeps an admin to their own documents (see core.access).
    return (
        select(BillingDocument)
        .join(BillingDocument.deal)
        .options(
            contains_eager(BillingDocument.deal).options(
                joinedload(Deal.contact), joinedload(Deal.company), joinedload(Deal.owner)
            )
        )
        .execution_options(populate_existing=True)
    )


def _read(document: BillingDocument) -> DocumentRead:
    deal = document.deal
    items = [LineItem.model_validate(item) for item in document.items]
    subtotal, tax, total = totals(items, document.tax_percent)
    company = deal.company.name if deal.company else None
    return DocumentRead.model_validate(
        {
            **{
                name: getattr(document, name)
                for name in ("id", "kind", "deal_id", "status", "issued_on", "due_on")
            },
            "number": f"{PREFIX[document.kind]}-{document.year}-{document.sequence:04d}",
            "deal_title": deal.title,
            "customer_name": company or contact_name(deal.contact) or None,
            "customer_email": deal.contact.email if deal.contact else None,
            "seller_name": settings.business_name,
            "seller_details": settings.business_details,
            "prepared_by": deal.owner.full_name if deal.owner else None,
            "currency": document.currency,
            "items": [item.model_dump() for item in items],
            "tax_percent": document.tax_percent,
            "subtotal": subtotal,
            "tax": tax,
            "total": total,
            "notes": document.notes,
            "created_at": document.created_at,
        }
    )


async def _get(session: AsyncSession, document_id: uuid.UUID) -> BillingDocument:
    document = await session.scalar(_query().where(BillingDocument.id == document_id))
    if document is None:
        raise NotFoundError("Document not found")
    return document


async def _add(session: AsyncSession, document: BillingDocument) -> DocumentRead:
    # One numbering run per kind, held until commit so two requests can't share a number.
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtext(:key))"), {"key": f"billing:{document.kind}"}
    )
    # A Core table query: numbering spans every owner, whatever the session is scoped to.
    table = BillingDocument.__table__
    latest = await session.scalar(
        select(func.max(table.c.sequence)).where(
            table.c.kind == document.kind, table.c.year == document.year
        )
    )
    document.sequence = (latest or 0) + 1
    session.add(document)
    await session.commit()
    return _read(await _get(session, document.id))


@router.get("", response_model=list[DocumentRead])
async def list_documents(session: SessionDep, _: CurrentUser, deal_id: uuid.UUID | None = None):
    query = _query().order_by(BillingDocument.created_at.desc()).limit(200)
    if deal_id:
        query = query.where(BillingDocument.deal_id == deal_id)
    return [_read(document) for document in (await session.scalars(query)).unique()]


@router.get("/{document_id}", response_model=DocumentRead)
async def get_document(document_id: uuid.UUID, session: SessionDep, _: CurrentUser):
    return _read(await _get(session, document_id))


@router.post("", response_model=DocumentRead, status_code=status.HTTP_201_CREATED)
async def create_document(data: DocumentCreate, session: SessionDep, _: WorkingUser):
    deal = await session.scalar(select(Deal).where(Deal.id == data.deal_id))
    if deal is None:
        raise NotFoundError("Deal not found")
    today = today_utc()
    return await _add(
        session,
        BillingDocument(
            kind=data.kind,
            year=today.year,
            deal_id=deal.id,
            status="draft",
            issued_on=today,
            due_on=data.due_on,
            currency=deal.currency,
            items=[item.model_dump(mode="json") for item in data.items],
            tax_percent=data.tax_percent,
            notes=data.notes,
        ),
    )


@router.patch("/{document_id}", response_model=DocumentRead)
async def set_status(
    document_id: uuid.UUID, data: StatusUpdate, session: SessionDep, _: WorkingUser
):
    document = await _get(session, document_id)
    if data.status not in STATUSES[document.kind]:
        raise BadRequestError(f"That status doesn't apply to a {document.kind}")
    document.status = data.status
    await session.commit()
    return _read(await _get(session, document_id))


@router.post(
    "/{document_id}/invoice", response_model=DocumentRead, status_code=status.HTTP_201_CREATED
)
async def invoice_quote(document_id: uuid.UUID, session: SessionDep, _: WorkingUser):
    """A draft invoice with an accepted quote's lines."""
    quote = await _get(session, document_id)
    if quote.kind != "quote" or quote.status != "accepted":
        raise ConflictError("Only an accepted quote can be invoiced")
    today = today_utc()
    copied = {
        name: getattr(quote, name)
        for name in ("deal_id", "currency", "items", "tax_percent", "notes")
    }
    return await _add(
        session,
        BillingDocument(kind="invoice", year=today.year, status="draft", issued_on=today, **copied),
    )


@router.delete("/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_document(document_id: uuid.UUID, session: SessionDep, _: WorkingUser):
    document = await _get(session, document_id)
    if document.status != "draft":
        raise ConflictError("Only a draft can be deleted. Void or decline it instead")
    await session.delete(document)
    await session.commit()
