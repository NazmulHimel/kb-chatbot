"""Log in, refresh, log out, and who am I."""

from __future__ import annotations

from fastapi import APIRouter, Response, status

from kbbot.api.deps import ClientAddressDep, ContainerDep, PrincipalDep
from kbbot.api.schemas.auth import LoginOut, LoginRequest, RefreshRequest, UserOut
from kbbot.core.config import RateRule
from kbbot.core.errors import Unauthenticated

router = APIRouter(prefix="/auth", tags=["auth"])


@router.post("/login", response_model=LoginOut)
async def log_in(
    body: LoginRequest, container: ContainerDep, address: ClientAddressDep
) -> LoginOut:
    """A new login. 401 for a wrong e-mail or password (the same answer for both); 429 with
    `Retry-After` after several wrong passwords for one address, or too many tries from one
    client address."""
    container.rate_limiter.hit(RateRule.LOGIN, address)
    return LoginOut.of(await container.log_in.execute(body.email, body.password))


@router.post("/refresh", response_model=LoginOut)
async def refresh(body: RefreshRequest, container: ContainerDep) -> LoginOut:
    """A new pair for a refresh token, which is then used up. 401 if it is unknown, expired,
    or ended; a refresh token used a second time ends its whole login."""
    return LoginOut.of(await container.refresh_login.execute(body.refresh_token))


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def log_out(body: RefreshRequest, container: ContainerDep) -> Response:
    """End the login the refresh token belongs to. Always 204: an unknown token has nothing
    left to end. The access token stays valid until it expires."""
    await container.log_out.execute(body.refresh_token)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.get("/me", response_model=UserOut)
async def me(principal: PrincipalDep, container: ContainerDep) -> UserOut:
    """The logged-in user; 401 if the user no longer exists or is deactivated."""
    user = await container.users.get(principal.tenant_id, principal.user_id)
    if user is None or not user.active:
        raise Unauthenticated("Please log in")
    return UserOut.of(user)
