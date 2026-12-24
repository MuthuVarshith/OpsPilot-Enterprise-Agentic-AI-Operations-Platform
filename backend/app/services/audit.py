from __future__ import annotations

import uuid
from typing import Any

import structlog
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.redaction import redact
from app.models import AuditEvent
from app.security.principal import Principal


def record_audit(
    session: AsyncSession,
    *,
    actor: Principal | None,
    action: str,
    resource_type: str,
    resource_id: Any = None,
    outcome: str = "success",
    workflow_id: uuid.UUID | None = None,
    details: dict[str, Any] | None = None,
    actor_label: str | None = None,
) -> None:
    """Added to the caller's transaction, so a change and its audit record are saved together or not at all."""
    session.add(
        AuditEvent(
            actor_id=actor.user_id if actor else None,
            actor_label=actor_label or (actor.email if actor else "system"),
            action=action,
            outcome=outcome,
            resource_type=resource_type,
            workflow_id=workflow_id,
            resource_id=str(resource_id) if resource_id is not None else None,
            details=redact(details or {}),
            correlation_id=structlog.contextvars.get_contextvars().get("correlation_id"),
        )
    )
