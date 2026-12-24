from __future__ import annotations

import uuid
from dataclasses import dataclass

from app.core.errors import PermissionDeniedError
from app.models import User


@dataclass(frozen=True, slots=True)
class Principal:
    """Who is acting. Agents always act with the permissions of the person who started them."""

    user_id: uuid.UUID
    email: str
    full_name: str
    role: str
    permissions: frozenset[str]

    @classmethod
    def of(cls, user: User) -> Principal:
        return cls(user.id, user.email, user.full_name, user.role.name, user.permission_codes)

    def can(self, permission: str) -> bool:
        return permission in self.permissions

    def require(self, permission: str) -> None:
        if not self.can(permission):
            raise PermissionDeniedError(f"Your role ({self.role}) does not include '{permission}'")
