from unittest.mock import AsyncMock

import pytest

from app.core.exceptions import BadRequestError, EmailDeliveryError
from app.modules.activities.models import ActivityType
from app.modules.companies.service import CompanyService
from app.modules.contacts.service import ContactService
from app.modules.emails.schemas import EmailSendRequest
from app.modules.emails.service import EmailService
from app.modules.users.service import UserService
from tests.fakes import FakeMailer, FakeStorage
from tests.unit.conftest import make_activity, make_company, make_contact, make_user, mock_repos


async def test_send_to_contact_emails_and_logs_activity(
    emails: EmailService, mailer: FakeMailer
) -> None:
    sender = make_user(full_name="Ada Admin", email="ada@example.com")
    contact = make_contact(first_name="Jane", last_name="Doe", email="jane@acme.com")
    emails.contacts.get.return_value = contact
    emails.activities.create.return_value = make_activity(type=ActivityType.EMAIL)

    await emails.send_to_contact(
        EmailSendRequest(contact_id=contact.id, subject="Hello", body="Hi Jane"), user=sender
    )

    [mail] = mailer.outbox
    assert mail.to == "Jane Doe <jane@acme.com>"
    assert mail.from_name == "Ada Admin via Auto CRM"
    assert mail.reply_to == "Ada Admin <ada@example.com>"
    logged = emails.activities.create.await_args.args[0]
    assert (logged.type, logged.subject, logged.contact_id) == (
        ActivityType.EMAIL,
        "Hello",
        contact.id,
    )


async def test_send_to_contact_without_email_is_rejected(
    emails: EmailService, mailer: FakeMailer
) -> None:
    emails.contacts.get.return_value = make_contact(email=None)

    with pytest.raises(BadRequestError, match="no email address"):
        await emails.send_to_contact(
            EmailSendRequest(contact_id=make_contact().id, subject="Hi", body="Hi"),
            user=make_user(),
        )
    assert mailer.outbox == []


async def test_failed_send_is_not_logged(emails: EmailService) -> None:
    emails.contacts.get.return_value = make_contact()
    emails.mailer.send = AsyncMock(side_effect=EmailDeliveryError())

    with pytest.raises(EmailDeliveryError):
        await emails.send_to_contact(
            EmailSendRequest(contact_id=make_contact().id, subject="Hi", body="Hi"),
            user=make_user(),
        )
    emails.activities.create.assert_not_awaited()


@pytest.fixture
def mailer() -> FakeMailer:
    return FakeMailer()


@pytest.fixture
def emails(session: AsyncMock, mailer: FakeMailer) -> EmailService:
    service = EmailService(session, mailer)
    service.contacts = AsyncMock()
    service.activities = AsyncMock()
    return service


@pytest.fixture
def storage() -> FakeStorage:
    return FakeStorage()


async def test_contact_avatar_set_replace_and_remove(
    session: AsyncMock, storage: FakeStorage
) -> None:
    service = ContactService(session, storage)
    mock_repos(service, "repo")
    contact = make_contact()
    service.repo.get.return_value = contact

    await service.set_avatar(contact.id, b"first")
    first_key = contact.avatar_key
    await service.set_avatar(contact.id, b"second")

    assert first_key is not None and first_key.startswith(f"contacts/{contact.id}/")
    assert list(storage.files) == [contact.avatar_key]  # the old file was deleted

    await service.remove_avatar(contact.id)
    assert contact.avatar_key is None
    assert storage.files == {}


async def test_deleting_contact_deletes_its_avatar(
    session: AsyncMock, storage: FakeStorage
) -> None:
    service = ContactService(session, storage)
    mock_repos(service, "repo")
    storage.files["contacts/1/a.webp"] = (b"a", "image/webp")
    service.repo.get.return_value = make_contact(avatar_key="contacts/1/a.webp")

    await service.delete(make_contact().id)

    assert storage.files == {}


async def test_remove_avatar_without_one_is_a_no_op(
    session: AsyncMock, storage: FakeStorage
) -> None:
    service = ContactService(session, storage)
    mock_repos(service, "repo")
    service.repo.get.return_value = make_contact()

    await service.remove_avatar(make_contact().id)

    session.commit.assert_not_awaited()


async def test_company_logo_set_remove_and_delete(session: AsyncMock, storage: FakeStorage) -> None:
    service = CompanyService(session, storage)
    mock_repos(service, "repo")
    company = make_company()
    service.repo.get.return_value = company

    await service.set_logo(company.id, b"logo")
    assert company.logo_key is not None and company.logo_key in storage.files

    await service.remove_logo(company.id)
    assert company.logo_key is None and storage.files == {}
    await service.remove_logo(company.id)  # nothing left to remove

    await service.set_logo(company.id, b"logo")
    await service.delete(company.id)
    assert storage.files == {}


async def test_user_avatar_set_and_remove(session: AsyncMock, storage: FakeStorage) -> None:
    service = UserService(session, storage)
    user = make_user()

    await service.set_avatar(user, b"me")
    assert user.avatar_key is not None and user.avatar_key.startswith(f"users/{user.id}/")

    first_key = user.avatar_key
    await service.set_avatar(user, b"replacement")
    assert user.avatar_key != first_key
    assert first_key not in storage.files

    await service.remove_avatar(user)
    assert user.avatar_key is None and storage.files == {}
    await service.remove_avatar(user)  # no-op
