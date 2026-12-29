from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, or_, select

from app.api.deps import DbSession, Deps, PageArgs, allow
from app.core.errors import ConflictError
from app.models import Incident, IncidentComment, Service, Workflow
from app.models.enums import ACTIVE_WORKFLOW, IncidentStatus, IncidentType, Severity, TicketKind
from app.schemas.api import (
    CommentBody,
    CommentOut,
    IncidentCreate,
    IncidentOut,
    IncidentPatch,
    Page,
    WorkflowStarted,
)
from app.security.principal import Principal
from app.services import incidents as service

router = APIRouter(tags=["incidents"])
Reader = Annotated[Principal, Depends(allow("incidents:read"))]
Writer = Annotated[Principal, Depends(allow("incidents:write"))]
Runner = Annotated[Principal, Depends(allow("workflows:run"))]


def incident_out(i: Incident, workflow: tuple[uuid.UUID, str] | None = None) -> IncidentOut:
    return IncidentOut(
        id=i.id,
        reference=i.reference,
        kind=i.kind,
        project=i.project.name if i.project else None,
        bug=i.bug,
        title=i.title,
        description=i.description,
        status=i.status,
        severity=i.severity,
        incident_type=i.incident_type,
        environment=i.environment,
        service=i.service.name if i.service else None,
        reporter=i.reporter.full_name,
        source=i.source,
        external_ref=i.external_ref,
        resolution=i.resolution,
        created_at=i.created_at,
        updated_at=i.updated_at,
        resolved_at=i.resolved_at,
        workflow_id=workflow[0] if workflow else None,
        workflow_status=workflow[1] if workflow else None,
    )


async def _latest_workflows(s: DbSession, ids: list[uuid.UUID]) -> dict[uuid.UUID, tuple[uuid.UUID, str]]:
    rows = await s.execute(
        select(Workflow.incident_id, Workflow.id, Workflow.status)
        .where(Workflow.incident_id.in_(ids))
        .distinct(Workflow.incident_id)
        .order_by(Workflow.incident_id, Workflow.created_at.desc())
    )
    return {incident: (workflow, status) for incident, workflow, status in rows}


@router.post("/incidents", status_code=201)
async def create_incident(body: IncidentCreate, principal: Writer, c: Deps) -> IncidentOut:
    return incident_out(await service.create(c.db, c.hub, principal, **body.model_dump()))


@router.get("/incidents")
async def list_incidents(
    _: Reader,
    s: DbSession,
    page: PageArgs,
    kind: TicketKind | None = None,
    status: Annotated[list[IncidentStatus] | None, Query()] = None,
    severity: Annotated[list[Severity] | None, Query()] = None,
    incident_type: IncidentType | None = None,
    service_name: Annotated[str | None, Query(alias="service", max_length=100)] = None,
    q: Annotated[str | None, Query(max_length=200)] = None,
) -> Page[IncidentOut]:
    query = select(Incident)
    if kind:
        query = query.where(Incident.kind == kind)
    if status:
        query = query.where(Incident.status.in_(status))
    if severity:
        query = query.where(Incident.severity.in_(severity))
    if incident_type:
        query = query.where(Incident.incident_type == incident_type)
    if service_name:
        query = query.where(
            Incident.service_id == select(Service.id).where(Service.name == service_name).scalar_subquery()
        )
    if q:
        conditions = [
            Incident.title.icontains(q, autoescape=True),
            Incident.description.icontains(q, autoescape=True),
        ]
        digits = q.upper().removeprefix("INC-").removeprefix("BUG-")
        if digits.isdigit() and len(digits) < 10:
            conditions.append(Incident.number == int(digits))
        query = query.where(or_(*conditions))
    total = await s.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = (
        await s.scalars(
            query.order_by(Incident.created_at.desc(), Incident.id).limit(page.limit).offset(page.offset)
        )
    ).all()
    workflows = await _latest_workflows(s, [i.id for i in rows])
    return Page(
        items=[incident_out(i, workflows.get(i.id)) for i in rows],
        total=total,
        limit=page.limit,
        offset=page.offset,
    )


@router.get("/incidents/{incident_id}")
async def get_incident(incident_id: uuid.UUID, _: Reader, s: DbSession) -> IncidentOut:
    incident = await service.get(s, incident_id)
    return incident_out(incident, (await _latest_workflows(s, [incident_id])).get(incident_id))


@router.patch("/incidents/{incident_id}")
async def update_incident(
    incident_id: uuid.UUID, body: IncidentPatch, principal: Writer, c: Deps
) -> IncidentOut:
    changes = body.model_dump(exclude_unset=True)
    status, resolution = changes.pop("status", None), changes.pop("resolution", None)
    if status or resolution:
        async with c.db.session() as s:
            current = await service.get(s, incident_id)
            running = await s.scalar(
                select(Workflow.id).where(
                    Workflow.incident_id == incident_id, Workflow.status.in_(ACTIVE_WORKFLOW)
                )
            )
        if status and running:
            raise ConflictError("An investigation is running and sets the status itself. Cancel it first")
        await service.set_status(c.db, c.hub, principal, incident_id, status or current.status, resolution)
    if changes:
        await service.update(c.db, principal, incident_id, changes)
    async with c.db.session() as s:
        return incident_out(
            await service.get(s, incident_id), (await _latest_workflows(s, [incident_id])).get(incident_id)
        )


@router.get("/incidents/{incident_id}/comments")
async def list_comments(incident_id: uuid.UUID, _: Reader, s: DbSession) -> list[CommentOut]:
    await service.get(s, incident_id)
    rows = await s.scalars(
        select(IncidentComment)
        .where(IncidentComment.incident_id == incident_id)
        .order_by(IncidentComment.created_at)
    )
    return [CommentOut.model_validate(r) for r in rows]


@router.post("/incidents/{incident_id}/comments", status_code=201)
async def add_comment(
    incident_id: uuid.UUID, body: CommentBody, principal: Writer, c: Deps
) -> dict[str, str]:
    incident, _ = await service.comment(c.db, c.hub, principal, incident_id, body.body)
    return {"incident": incident.reference}


@router.post("/incidents/{incident_id}/investigate", status_code=202)
async def investigate(incident_id: uuid.UUID, principal: Runner, c: Deps) -> WorkflowStarted:
    return WorkflowStarted(workflow_id=await c.workflows.investigate(principal, incident_id))
