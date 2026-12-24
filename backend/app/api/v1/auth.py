from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Cookie, Depends, Request, Response
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.api.deps import AnyUser, DbSession, Deps, allow, client_ip
from app.container import Container
from app.core.errors import AuthenticationError, ConflictError, NotFoundError
from app.models import Role, User
from app.models.base import utcnow
from app.schemas.api import LoginBody, Session, UserCreate, UserOut, UserPatch
from app.security.principal import Principal
from app.security.tokens import hash_password, verify_password
from app.services.audit import record_audit

router = APIRouter(tags=["auth"])
COOKIE = "opspilot_refresh"
Admin = Annotated[Principal, Depends(allow("users:manage"))]


def user_out(user: User) -> UserOut:
    return UserOut(
        id=user.id,
        email=user.email,
        full_name=user.full_name,
        role=user.role.name,
        is_active=user.is_active,
        permissions=sorted(user.permission_codes),
        last_login_at=user.last_login_at,
    )


async def _session(container: Container, response: Response, user: User) -> Session:
    token, seconds = container.tokens.access_token(user.id)
    response.set_cookie(
        COOKIE,
        await container.tokens.issue_refresh(user.id),
        httponly=True,
        samesite="strict",
        path="/api/v1/auth",
        secure=container.settings.cookie_secure,
        max_age=int(container.tokens.refresh_lifetime.total_seconds()),
    )
    return Session(access_token=token, expires_in=seconds, user=user_out(user))


@router.post("/auth/login")
async def login(body: LoginBody, request: Request, response: Response, c: Deps) -> Session:
    ip = client_ip(request, c.settings.trusted_proxy_count)
    await c.limiter.hit(f"login:ip:{ip}", c.settings.login_rate_limit * 3)
    await c.limiter.hit(f"login:email:{body.email.lower()}", c.settings.login_rate_limit)
    async with c.db.session() as s:
        user = await s.scalar(select(User).where(func.lower(User.email) == body.email.lower()))
        ok = (
            await verify_password(user.password_hash if user else None, body.password)
            and user is not None
            and user.is_active
        )
        record_audit(
            s,
            actor=None,
            actor_label=body.email[:200],
            action="auth.login",
            resource_type="user",
            resource_id=user.id if user else None,
            outcome="success" if ok else "denied",
            details={"ip": ip},
        )
        if ok and user:
            user.last_login_at = utcnow()
    if not ok or user is None:
        raise AuthenticationError("Email or password is wrong", code="invalid_credentials")
    return await _session(c, response, user)


@router.post("/auth/refresh")
async def refresh(
    response: Response, c: Deps, opspilot_refresh: Annotated[str | None, Cookie()] = None
) -> Session:
    if not opspilot_refresh:
        raise AuthenticationError("Sign in first")
    user_id = await c.tokens.use_refresh(opspilot_refresh)
    async with c.db.session() as s:
        user = await s.get(User, user_id)
    if user is None or not user.is_active:
        raise AuthenticationError("This account is not active")
    return await _session(c, response, user)


@router.post("/auth/logout", status_code=204)
async def logout(
    response: Response, c: Deps, opspilot_refresh: Annotated[str | None, Cookie()] = None
) -> None:
    if opspilot_refresh:
        try:
            await c.tokens.use_refresh(opspilot_refresh)
        except AuthenticationError:
            pass
    response.delete_cookie(COOKIE, path="/api/v1/auth")


@router.get("/auth/me")
async def me(principal: AnyUser, s: DbSession) -> UserOut:
    return user_out(await s.get_one(User, principal.user_id))


@router.get("/users")
async def list_users(_: Admin, s: DbSession) -> list[UserOut]:
    return [user_out(u) for u in await s.scalars(select(User).order_by(User.full_name))]


@router.post("/users", status_code=201)
async def create_user(body: UserCreate, admin: Admin, c: Deps) -> UserOut:
    hashed = await hash_password(body.password)
    try:
        async with c.db.session() as s:
            role = await s.scalar(select(Role).where(Role.name == body.role))
            assert role is not None
            user = User(email=body.email, full_name=body.full_name, password_hash=hashed, role=role)
            s.add(user)
            await s.flush()
            record_audit(
                s,
                actor=admin,
                action="user.create",
                resource_type="user",
                resource_id=user.id,
                details={"email": body.email, "role": body.role},
            )
    except IntegrityError as exc:
        raise ConflictError("A user with this email already exists") from exc
    return user_out(user)


@router.patch("/users/{user_id}")
async def update_user(user_id: uuid.UUID, body: UserPatch, admin: Admin, c: Deps) -> UserOut:
    if user_id == admin.user_id:
        raise ConflictError("You cannot change your own role or access")
    async with c.db.session() as s:
        user = await s.get(User, user_id)
        if user is None:
            raise NotFoundError("This user does not exist")
        if body.role:
            user.role = (await s.scalars(select(Role).where(Role.name == body.role))).one()
        if body.is_active is not None:
            user.is_active = body.is_active
        record_audit(
            s,
            actor=admin,
            action="user.update",
            resource_type="user",
            resource_id=user_id,
            details=body.model_dump(exclude_none=True),
        )
    return user_out(user)
