from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import InvalidInputError, NotFoundError
from app.database.session import Database
from app.integrations.hub import IntegrationHub
from app.models import Incident, IncidentComment, Service
from app.models.base import utcnow
from app.models.enums import DataMode, IncidentStatus, TicketKind
from app.security.principal import Principal
from app.services.audit import record_audit


async def get(s: AsyncSession, incident_id: uuid.UUID, *, lock: bool = False) -> Incident:
    query = select(Incident).where(Incident.id == incident_id)
    incident = await s.scalar(query.with_for_update(of=Incident) if lock else query)
    if incident is None:
        raise NotFoundError("This incident does not exist")
    return incident


async def _service_id(s: AsyncSession, name: str) -> uuid.UUID:
    found = await s.scalar(select(Service.id).where(Service.name == name))
    if found is None:
        raise InvalidInputError(f"There is no service named {name}")
    return found


async def create(
    db: Database,
    hub: IntegrationHub,
    actor: Principal,
    *,
    title: str,
    description: str,
    severity: str | None = None,
    service: str | None = None,
    environment: str | None = None,
    source: str = "manual",
    kind: TicketKind = TicketKind.INCIDENT,
    project_id: uuid.UUID | None = None,
    bug: dict[str, Any] | None = None,
) -> Incident:
    ticketing = hub.ticketing
    async with db.session() as s:
        incident = Incident(
            kind=kind,
            project_id=project_id,
            bug=bug,
            title=title,
            description=description,
            severity=severity,
            environment=environment,
            source=source,
            reporter_id=actor.user_id,
            service_id=await _service_id(s, service) if service else None,
        )
        s.add(incident)
        await s.flush()
        incident_id = incident.id
        # Inside the transaction: if the outside tracker refuses, no half-created incident is left behind.
        incident.external_ref = await ticketing.create(title, description, severity)
        record_audit(
            s,
            actor=actor,
            action="incident.create",
            resource_type="incident",
            resource_id=incident_id,
            details={"title": title, "source": source, "kind": kind},
        )
    async with db.session() as s:
        return await get(s, incident_id)


async def update(
    db: Database,
    actor: Principal,
    incident_id: uuid.UUID,
    changes: dict[str, Any],
    actor_label: str | None = None,
) -> Incident:
    async with db.session() as s:
        incident = await get(s, incident_id, lock=True)
        if "service" in changes:
            name = changes.pop("service")
            changes["service_id"] = await _service_id(s, name) if name else None
        before = {k: getattr(incident, k) for k in changes}
        for key, value in changes.items():
            setattr(incident, key, value)
        record_audit(
            s,
            actor=actor,
            action="incident.update",
            resource_type="incident",
            resource_id=incident_id,
            details={
                "before": {k: str(v) for k, v in before.items()},
                "after": {k: str(v) for k, v in changes.items()},
                "agent": actor_label,
            },
        )
    async with db.session() as s:
        return await get(s, incident_id)


async def comment(
    db: Database,
    hub: IntegrationHub,
    actor: Principal,
    incident_id: uuid.UUID,
    body: str,
    author_label: str | None = None,
) -> tuple[Incident, str | None]:
    async with db.session() as s:
        incident = await get(s, incident_id)
        s.add(
            IncidentComment(
                incident_id=incident_id,
                author_id=None if author_label else actor.user_id,
                author_label=author_label or actor.full_name,
                body=body,
            )
        )
        record_audit(
            s, actor=actor, action="incident.comment", resource_type="incident", resource_id=incident_id
        )
        if incident.external_ref and hub.ticketing.mode is DataMode.LIVE:
            await hub.ticketing.comment(incident.external_ref, body)
            return incident, incident.external_ref
        return incident, None


async def set_status(
    db: Database,
    hub: IntegrationHub,
    actor: Principal,
    incident_id: uuid.UUID,
    status: str,
    resolution: str | None = None,
) -> tuple[Incident, str | None]:
    async with db.session() as s:
        incident = await get(s, incident_id, lock=True)
        before, incident.status = incident.status, status
        if status in (IncidentStatus.RESOLVED, IncidentStatus.CLOSED):
            incident.resolved_at = incident.resolved_at or utcnow()
        else:
            incident.resolved_at = None
        if resolution:
            incident.resolution = resolution
        record_audit(
            s,
            actor=actor,
            action="incident.status",
            resource_type="incident",
            resource_id=incident_id,
            details={"before": before, "after": status},
        )
        if before != status and incident.external_ref and hub.ticketing.mode is DataMode.LIVE:
            if await hub.ticketing.set_status(incident.external_ref, status):
                return incident, incident.external_ref
        return incident, None
