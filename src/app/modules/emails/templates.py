"""Each admin's own reusable emails."""

import uuid

from fastapi import APIRouter, status
from sqlalchemy import func, select

from app.core.database import SessionDep
from app.core.exceptions import ConflictError, NotFoundError
from app.modules.auth.dependencies import WorkingUser
from app.modules.emails.models import EmailTemplate
from app.modules.emails.schemas import TemplateRead, TemplateWrite
from app.modules.users.models import User

MAX_TEMPLATES = 100

router = APIRouter(prefix="/emails/templates", tags=["emails"])


async def _own(session: SessionDep, template_id: uuid.UUID, user: User) -> EmailTemplate:
    template = await session.get(EmailTemplate, template_id)
    if template is None or template.owner_id != user.id:
        raise NotFoundError("Template not found")
    return template


@router.get("", response_model=list[TemplateRead])
async def list_templates(session: SessionDep, user: WorkingUser):
    query = select(EmailTemplate).where(EmailTemplate.owner_id == user.id)
    return (await session.scalars(query.order_by(func.lower(EmailTemplate.name)))).all()


@router.post("", response_model=TemplateRead, status_code=status.HTTP_201_CREATED)
async def create_template(data: TemplateWrite, session: SessionDep, user: WorkingUser):
    count = await session.scalar(
        select(func.count()).select_from(EmailTemplate).where(EmailTemplate.owner_id == user.id)
    )
    if (count or 0) >= MAX_TEMPLATES:
        raise ConflictError(f"You can keep up to {MAX_TEMPLATES} templates")
    template = EmailTemplate(owner_id=user.id, **data.model_dump())
    session.add(template)
    await session.commit()
    await session.refresh(template)
    return template


@router.put("/{template_id}", response_model=TemplateRead)
async def update_template(
    template_id: uuid.UUID, data: TemplateWrite, session: SessionDep, user: WorkingUser
):
    template = await _own(session, template_id, user)
    for field, value in data.model_dump().items():
        setattr(template, field, value)
    await session.commit()
    await session.refresh(template)
    return template


@router.delete("/{template_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_template(template_id: uuid.UUID, session: SessionDep, user: WorkingUser):
    await session.delete(await _own(session, template_id, user))
    await session.commit()
