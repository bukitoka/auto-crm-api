from fastapi import APIRouter

from app.modules.activities.router import router as activities_router
from app.modules.ai.router import router as ai_router
from app.modules.assistant.router import router as assistant_router
from app.modules.auth.router import router as auth_router
from app.modules.billing.router import router as billing_router
from app.modules.calendar.router import router as calendar_router
from app.modules.calendar.router import schedule_router
from app.modules.chat.public import router as chat_widget_router
from app.modules.chat.router import router as chat_router
from app.modules.companies.router import router as companies_router
from app.modules.contacts.router import router as contacts_router
from app.modules.custom_fields.router import router as custom_fields_router
from app.modules.dashboard.router import router as dashboard_router
from app.modules.deals.router import router as deals_router
from app.modules.documents.router import router as documents_router
from app.modules.duplicates.router import router as duplicates_router
from app.modules.emails.router import router as emails_router
from app.modules.emails.templates import router as email_templates_router
from app.modules.integrations.router import router as integrations_router
from app.modules.passkeys.router import router as passkeys_router
from app.modules.pipeline.router import router as pipeline_router
from app.modules.tasks.router import router as tasks_router
from app.modules.users.router import router as users_router
from app.modules.webhooks.router import router as webhooks_router
from app.modules.workspace_sync.router import router as workspace_sync_router

api_router = APIRouter()
api_router.include_router(auth_router)
api_router.include_router(users_router)
api_router.include_router(passkeys_router)
api_router.include_router(companies_router)
api_router.include_router(contacts_router)
api_router.include_router(pipeline_router)
api_router.include_router(deals_router)
api_router.include_router(activities_router)
api_router.include_router(tasks_router)
api_router.include_router(calendar_router)
api_router.include_router(schedule_router)
api_router.include_router(documents_router)
api_router.include_router(duplicates_router)
api_router.include_router(workspace_sync_router)
api_router.include_router(dashboard_router)
api_router.include_router(ai_router)
api_router.include_router(assistant_router)
api_router.include_router(emails_router)
api_router.include_router(email_templates_router)
api_router.include_router(webhooks_router)
api_router.include_router(custom_fields_router)
api_router.include_router(billing_router)
api_router.include_router(chat_router)
api_router.include_router(chat_widget_router)
api_router.include_router(integrations_router)
