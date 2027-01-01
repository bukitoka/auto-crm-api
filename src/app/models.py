"""Imports every ORM model so `Base.metadata` knows all tables (used by Alembic)."""

from app.modules.activities.models import Activity
from app.modules.ai.models import AIRequest
from app.modules.assistant.models import Conversation, ConversationMessage
from app.modules.billing.models import BillingDocument
from app.modules.calendar.models import CalendarEvent
from app.modules.chat.models import ChatConversation, ChatMessage, ChatSettings
from app.modules.companies.models import Company
from app.modules.contacts.models import Contact
from app.modules.custom_fields.models import CustomField
from app.modules.deals.models import Deal
from app.modules.documents.models import Document
from app.modules.emails.models import EmailTemplate
from app.modules.integrations.models import LeadRouting
from app.modules.passkeys.models import Passkey
from app.modules.pipeline.models import Pipeline, PipelineStage
from app.modules.tasks.models import Task
from app.modules.users.models import User
from app.modules.webhooks.models import WebhookDelivery, WebhookSubscription
from app.modules.workspace_sync.models import SyncConnection, SyncImport
from app.shared.models import Base

__all__ = [
    "AIRequest",
    "Activity",
    "Base",
    "BillingDocument",
    "CalendarEvent",
    "ChatConversation",
    "ChatMessage",
    "ChatSettings",
    "Company",
    "Contact",
    "Conversation",
    "ConversationMessage",
    "CustomField",
    "Deal",
    "Document",
    "EmailTemplate",
    "LeadRouting",
    "Passkey",
    "Pipeline",
    "PipelineStage",
    "SyncConnection",
    "SyncImport",
    "Task",
    "User",
    "WebhookDelivery",
    "WebhookSubscription",
]
