from typing import Annotated

from fastapi import APIRouter, Depends, status
from fastapi.security import HTTPAuthorizationCredentials

from app.core.exceptions import AuthenticationError
from app.core.rate_limit import login_limiter, setup_limiter
from app.modules.auth.dependencies import AuthServiceDep, CurrentUser, bearer_scheme
from app.modules.auth.schemas import (
    LoginRequest,
    RegisterRequest,
    SetupStatus,
    TokenResponse,
)
from app.modules.users.schemas import UserRead

router = APIRouter(prefix="/auth", tags=["auth"])


@router.get("/setup", response_model=SetupStatus)
async def setup_status(service: AuthServiceDep):
    return await service.setup_status()


@router.post(
    "/setup",
    response_model=UserRead,
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(setup_limiter)],
)
async def setup(data: RegisterRequest, service: AuthServiceDep):
    """Create the super admin of a new workspace. Answers 409 once the workspace is set up."""
    return await service.setup(data)


@router.post("/login", response_model=TokenResponse, dependencies=[Depends(login_limiter)])
async def login(data: LoginRequest, service: AuthServiceDep):
    return await service.login(data)


@router.post("/refresh", response_model=TokenResponse)
async def refresh(
    service: AuthServiceDep,
    bearer: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer_scheme)],
):
    if bearer is None:
        raise AuthenticationError()
    return await service.refresh(bearer.credentials)


@router.get("/me", response_model=UserRead)
async def me(user: CurrentUser):
    return user
