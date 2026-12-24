from __future__ import annotations

from collections.abc import Callable
from typing import Annotated, Any

import structlog
from fastapi import Depends, Query, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.container import Container
from app.core.errors import AuthenticationError
from app.models import User
from app.security.principal import Principal

_bearer = HTTPBearer(auto_error=False, description="Access token from /auth/login")


def get_container(request: Request) -> Container:
    return request.app.state.container


Deps = Annotated[Container, Depends(get_container)]


async def load_principal(container: Container, token: str) -> Principal:
    """Roles are read from the database on every request, so a change applies at once."""
    user_id = container.tokens.read_access(token)
    async with container.db.session() as s:
        user = await s.get(User, user_id)
        if user is None or not user.is_active:
            raise AuthenticationError("This account is not active")
        return Principal.of(user)


async def current_principal(
    container: Deps, credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)]
) -> Principal:
    if credentials is None:
        raise AuthenticationError("Sign in first")
    principal = await load_principal(container, credentials.credentials)
    structlog.contextvars.bind_contextvars(user_id=str(principal.user_id))
    await container.limiter.hit(f"user:{principal.user_id}", container.settings.api_rate_limit)
    return principal


def allow(permission: str) -> Callable[..., Any]:
    async def check(principal: Annotated[Principal, Depends(current_principal)]) -> Principal:
        principal.require(permission)
        return principal

    return check


async def db_session(container: Deps) -> Any:
    async with container.db.session() as s:
        yield s


DbSession = Annotated[AsyncSession, Depends(db_session)]
AnyUser = Annotated[Principal, Depends(current_principal)]


class Paging:
    def __init__(
        self, limit: int = Query(25, ge=1, le=100), offset: int = Query(0, ge=0, le=100_000)
    ) -> None:
        self.limit, self.offset = limit, offset


PageArgs = Annotated[Paging, Depends()]


def client_ip(request: Request, trusted_proxies: int) -> str:
    """X-Forwarded-For can be forged, so only as many entries as there are known proxies are believed."""
    if trusted_proxies:
        chain = [p.strip() for p in request.headers.get("x-forwarded-for", "").split(",") if p.strip()]
        if len(chain) >= trusted_proxies:
            return chain[-trusted_proxies]
    return request.client.host if request.client else "unknown"
