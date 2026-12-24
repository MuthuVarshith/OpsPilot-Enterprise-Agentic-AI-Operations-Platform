from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError
from redis.asyncio import Redis

from app.core.config import Settings
from app.core.errors import AuthenticationError

_hasher = PasswordHasher()
_ISSUER = "opspilot"
# Verified when the account does not exist, so response time does not reveal which emails are registered.
_DUMMY_HASH = _hasher.hash(uuid.uuid4().hex)


async def hash_password(password: str) -> str:
    return await asyncio.to_thread(_hasher.hash, password)


async def verify_password(stored: str | None, password: str) -> bool:
    def check() -> bool:
        try:
            return _hasher.verify(stored or _DUMMY_HASH, password) and stored is not None
        except (VerifyMismatchError, InvalidHashError):
            return False

    return await asyncio.to_thread(check)


class TokenService:
    """Short access tokens, plus refresh tokens that work once and are tracked in Redis so they can be revoked."""

    def __init__(self, settings: Settings, redis: Redis) -> None:
        self._secret = settings.jwt_secret.get_secret_value()
        self._access = timedelta(minutes=settings.access_token_minutes)
        self.refresh_lifetime = timedelta(days=settings.refresh_token_days)
        self._redis = redis

    def _encode(self, user_id: uuid.UUID, kind: str, lifetime: timedelta, jti: str) -> str:
        now = datetime.now(UTC)
        claims = {
            "iss": _ISSUER,
            "sub": str(user_id),
            "typ": kind,
            "jti": jti,
            "iat": now,
            "exp": now + lifetime,
        }
        return jwt.encode(claims, self._secret, algorithm="HS256")

    def _decode(self, token: str, kind: str) -> tuple[uuid.UUID, str]:
        try:
            claims = jwt.decode(
                token,
                self._secret,
                algorithms=["HS256"],
                issuer=_ISSUER,
                options={"require": ["exp", "sub", "typ", "jti"]},
            )
            if claims["typ"] != kind:
                raise AuthenticationError("Wrong kind of token")
            return uuid.UUID(claims["sub"]), claims["jti"]
        except (jwt.PyJWTError, ValueError) as exc:
            raise AuthenticationError("Your session is not valid. Sign in again") from exc

    def access_token(self, user_id: uuid.UUID) -> tuple[str, int]:
        return self._encode(user_id, "access", self._access, uuid.uuid4().hex), int(
            self._access.total_seconds()
        )

    def read_access(self, token: str) -> uuid.UUID:
        return self._decode(token, "access")[0]

    async def issue_refresh(self, user_id: uuid.UUID) -> str:
        jti = uuid.uuid4().hex
        await self._redis.set(f"refresh:{jti}", str(user_id), ex=self.refresh_lifetime)
        return self._encode(user_id, "refresh", self.refresh_lifetime, jti)

    async def use_refresh(self, token: str) -> uuid.UUID:
        user_id, jti = self._decode(token, "refresh")
        if not await self._redis.delete(f"refresh:{jti}"):
            raise AuthenticationError("Your session has ended. Sign in again")
        return user_id
