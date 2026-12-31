"""Account and automation tools, including super-admin-only operations."""

import secrets
import uuid
from typing import Any

from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import select

from app.modules.assistant.tools.definitions import NoParams, ToolContext
from app.modules.assistant.tools.results import _page
from app.modules.integrations.models import LeadRouting
from app.modules.users.schemas import AdminCreate, UserUpdate
from app.modules.webhooks.models import WebhookDelivery
from app.shared.validation import FullName


async def list_users(ctx: ToolContext, _: NoParams) -> dict[str, Any]:
    page = await ctx.users.list_page(_page(100), None, viewer=ctx.user)
    return {
        "users": [
            {
                "id": str(u.id),
                "name": u.full_name,
                "email": u.email,
                "active": u.is_active,
            }
            for u in page.items
        ],
        "current_user_id": str(ctx.user.id),
    }


class CreateAdminParams(BaseModel):
    email: EmailStr
    full_name: FullName


def _named(ctx: ToolContext, *names: str) -> bool:
    """Did the user name this person themselves? Stops text in records from doing it."""
    asked = ctx.asked.casefold()
    return any(name.casefold() in asked for name in names)


async def create_admin(ctx: ToolContext, params: CreateAdminParams) -> dict[str, Any]:
    if not _named(ctx, params.email):
        return {"error": "Ask the user to type the new admin's email address to confirm"}
    password = f"{secrets.token_urlsafe(12)}a7"  # always meets the password rule
    admin = await ctx.users.create_admin(
        AdminCreate(email=params.email, password=password, full_name=params.full_name)
    )
    return {
        "created_admin": {"id": str(admin.id), "name": admin.full_name, "email": admin.email},
        "temporary_password": password,
    }


class SetAdminActiveParams(BaseModel):
    user_id: uuid.UUID = Field(description="An admin from list_users")
    active: bool


async def set_admin_active(ctx: ToolContext, params: SetAdminActiveParams) -> dict[str, Any]:
    target = await ctx.users.get(params.user_id)
    if not _named(ctx, target.email, target.full_name):
        return {"error": "Ask the user to type that admin's name or email to confirm"}
    admin = await ctx.users.update(params.user_id, UserUpdate(is_active=params.active))
    return {"admin": {"id": str(admin.id), "name": admin.full_name, "active": admin.is_active}}


async def list_automations(ctx: ToolContext, _: NoParams) -> dict[str, Any]:
    page = await ctx.webhooks.list_page(_page(50))
    return {
        "webhook_subscriptions": [
            {"event": w.event, "target_url": w.target_url, "active": w.is_active}
            for w in page.items
        ]
    }


async def get_automation_health(ctx: ToolContext, _: NoParams) -> dict[str, Any]:
    routing = await ctx.session.get(LeadRouting, 1)
    deliveries = await ctx.session.scalars(
        select(WebhookDelivery).order_by(WebhookDelivery.created_at.desc()).limit(20)
    )
    return {
        "lead_routing": {
            "enabled": routing.enabled if routing else False,
            "response_hours": routing.response_hours if routing else 24,
        },
        "deliveries": [
            {
                "event": entry.event,
                "delivered": entry.delivered,
                "attempts": entry.attempts,
                "error": entry.error,
                "updated_at": entry.updated_at.isoformat(),
            }
            for entry in deliveries
        ],
    }
