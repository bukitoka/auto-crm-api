import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, status

from app.core.database import SessionDep
from app.core.rate_limit import login_limiter
from app.modules.auth.dependencies import CurrentUser
from app.modules.auth.schemas import TokenResponse
from app.modules.passkeys.schemas import (
    PasskeyLogin,
    PasskeyOptionsRequest,
    PasskeyRead,
    PasskeyRegistration,
)
from app.modules.passkeys.service import PasskeyService

router = APIRouter(tags=["passkeys"])
limited = [Depends(login_limiter)]


def get_passkey_service(session: SessionDep) -> PasskeyService:
    return PasskeyService(session)


Service = Annotated[PasskeyService, Depends(get_passkey_service)]


@router.post("/auth/passkeys/options", dependencies=limited)
async def login_options(service: Service) -> dict[str, Any]:
    return service.login_options()


@router.post("/auth/passkeys/login", response_model=TokenResponse, dependencies=limited)
async def login(data: PasskeyLogin, service: Service):
    return await service.login(data.credential)


@router.get("/users/me/passkeys", response_model=list[PasskeyRead])
async def list_passkeys(service: Service, user: CurrentUser):
    return await service.list_for(user)


@router.post("/users/me/passkeys/options", dependencies=limited)
async def registration_options(
    data: PasskeyOptionsRequest, service: Service, user: CurrentUser
) -> dict[str, Any]:
    return await service.registration_options(user, data.current_password)


@router.post("/users/me/passkeys", response_model=PasskeyRead, status_code=status.HTTP_201_CREATED)
async def register_passkey(data: PasskeyRegistration, service: Service, user: CurrentUser):
    return await service.register(user, data.name, data.credential)


@router.delete("/users/me/passkeys/{passkey_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_passkey(passkey_id: uuid.UUID, service: Service, user: CurrentUser):
    await service.remove(user, passkey_id)
