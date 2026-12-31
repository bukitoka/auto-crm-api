from fastapi import APIRouter, Depends, status

from app.core.rate_limit import login_limiter, setup_limiter
from app.modules.auth.dependencies import AuthServiceDep, CurrentUser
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


@router.get("/me", response_model=UserRead)
async def me(user: CurrentUser):
    return user
