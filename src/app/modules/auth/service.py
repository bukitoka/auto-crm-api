import logging
from functools import lru_cache

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.email import BaseMailer, get_mailer
from app.core.exceptions import AppError, AuthenticationError, BadRequestError
from app.core.rate_limit import account_limiter
from app.core.security import (
    create_access_token,
    create_password_reset_token,
    decode_access_token,
    decode_password_reset_token,
    hash_password,
    password_matches_fingerprint,
    verify_password,
)
from app.modules.auth.emails import password_reset_mail
from app.modules.auth.schemas import (
    ForgotPasswordRequest,
    LoginRequest,
    RegisterRequest,
    ResetPasswordRequest,
    SetupStatus,
    TokenResponse,
)
from app.modules.passkeys.service import remove_passkeys
from app.modules.users.models import SERVICE_ACCOUNT_EMAIL, User
from app.modules.users.repository import UserRepository
from app.modules.users.service import UserService, require_unguessable

logger = logging.getLogger(__name__)


@lru_cache
def _no_user_hash() -> str:
    return hash_password("no-such-account-0")


class AuthService:
    def __init__(self, session: AsyncSession, mailer: BaseMailer | None = None) -> None:
        self.session = session
        self.users = UserService(session)
        self.user_repo = UserRepository(session)
        self.mailer = mailer or get_mailer()

    async def setup_status(self) -> SetupStatus:
        return SetupStatus(needs_setup=not await self.user_repo.super_admin_exists())

    async def setup(self, data: RegisterRequest) -> User:
        return await self.users.setup(
            email=data.email, password=data.password, full_name=data.full_name
        )

    async def login(self, data: LoginRequest) -> TokenResponse:
        account = data.email.lower()
        account_limiter.check(account)
        user = await self.user_repo.get_by_email(data.email)
        # Verify even without a user, so response time does not reveal which emails exist.
        hashed = user.hashed_password if user else _no_user_hash()
        if not verify_password(data.password, hashed) or user is None:
            account_limiter.record(account)
            raise AuthenticationError("Incorrect email or password")
        account_limiter.clear(account)
        if not user.is_active:
            raise AuthenticationError("This account is disabled")
        return TokenResponse(access_token=create_access_token(user.id, user.hashed_password))

    async def user_from_token(self, token: str) -> User:
        decoded = decode_access_token(token)
        user = await self.user_repo.get(decoded[0]) if decoded else None
        if (
            decoded is None
            or user is None
            or not user.is_active
            or not password_matches_fingerprint(user.hashed_password, decoded[1])
        ):
            raise AuthenticationError("Invalid or expired token")
        return user

    async def request_password_reset(self, data: ForgotPasswordRequest) -> None:
        """Email a reset link if the account exists.

        The response is the same whether or not the email is registered (and even if
        sending fails), so this endpoint cannot be used to find out who has an account.
        """
        user = await self.user_repo.get_by_email(data.email)
        if user is None or not user.is_active or user.email == SERVICE_ACCOUNT_EMAIL:
            return
        token = create_password_reset_token(user.id, user.hashed_password)
        try:
            await self.mailer.send(password_reset_mail(user, token))
        except AppError:
            logger.warning("Password reset email for %s was not sent", user.email)

    async def reset_password(self, data: ResetPasswordRequest) -> None:
        decoded = decode_password_reset_token(data.token)
        user = await self.user_repo.get(decoded[0]) if decoded else None
        if (
            decoded is None
            or user is None
            or not user.is_active
            or not password_matches_fingerprint(user.hashed_password, decoded[1])
        ):
            raise BadRequestError("This reset link is invalid or has expired")
        require_unguessable(data.password, user)
        user.hashed_password = hash_password(data.password)
        await remove_passkeys(self.session, user.id)
        await self.session.commit()

    async def service_account(self) -> User:
        return await self.users.get_or_create_service_account()
