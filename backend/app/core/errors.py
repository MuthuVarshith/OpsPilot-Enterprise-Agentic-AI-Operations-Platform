"""Domain errors. The API layer maps each one to the same JSON error body."""

from __future__ import annotations

from typing import Any


class AppError(Exception):
    status = 400
    code = "bad_request"

    def __init__(self, message: str, *, code: str | None = None, details: Any = None) -> None:
        super().__init__(message)
        self.message = message
        self.code = code or self.code
        self.details = details


class NotFoundError(AppError):
    status, code = 404, "not_found"


class ConflictError(AppError):
    status, code = 409, "conflict"


class AuthenticationError(AppError):
    status, code = 401, "unauthenticated"


class PermissionDeniedError(AppError):
    status, code = 403, "permission_denied"


class InvalidInputError(AppError):
    status, code = 422, "invalid_input"


class RateLimitedError(AppError):
    status, code = 429, "rate_limited"


class IntegrationError(AppError):
    """An external system failed or refused. `transient` decides whether a retry makes sense."""

    status, code = 502, "integration_error"

    def __init__(
        self, message: str, *, transient: bool = False, code: str | None = None, details: Any = None
    ) -> None:
        super().__init__(message, code=code, details=details)
        self.transient = transient


class NotConfiguredError(IntegrationError):
    status, code = 409, "integration_not_configured"


class DependencyUnavailableError(Exception):
    """Something a workflow needs is down or not set up. The workflow pauses and can be resumed once it is repaired."""
