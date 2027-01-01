from functools import lru_cache

from sqlalchemy.ext.asyncio import AsyncSession

from app.core.exceptions import AuthenticationError
from app.core.rate_limit import account_limiter
from app.core.security import (
    create_access_token,
    decode_access_token,
    hash_password,
    password_matches_fingerprint,
    token_signed_in_at,
    verify_password,
)
from app.modules.auth.schemas import (
    LoginRequest,
    RegisterRequest,
    SetupStatus,
    TokenResponse,
)
from app.modules.users.models import User
from app.modules.users.repository import UserRepository
from app.modules.users.service import UserService


@lru_cache
def _no_user_hash() -> str:
    return hash_password("no-such-account-0")


class AuthService:
    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.users = UserService(session)
        self.user_repo = UserRepository(session)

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

    async def refresh(self, token: str) -> TokenResponse:
        """A fresh token for a still-valid one, keeping its original sign-in time."""
        user = await self.user_from_token(token)
        return TokenResponse(
            access_token=create_access_token(
                user.id, user.hashed_password, signed_in_at=token_signed_in_at(token)
            )
        )

    async def service_account(self) -> User:
        return await self.users.get_or_create_service_account()
