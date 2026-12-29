"""Bug tickets and the code projects they are about. A run of a bug ticket is a workflow like any other."""

from __future__ import annotations

import json
import uuid
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.api.deps import DbSession, Deps, allow
from app.api.v1.incidents import incident_out
from app.core.errors import ConflictError, IntegrationError, NotFoundError
from app.models import CodeProject
from app.models.enums import ProjectSource, TicketKind
from app.schemas.api import BugCreate, IncidentOut, ProjectBody
from app.security.principal import Principal
from app.services import incidents as service
from app.services.audit import record_audit

router = APIRouter(tags=["bugs"])
Reader = Annotated[Principal, Depends(allow("incidents:read"))]
Writer = Annotated[Principal, Depends(allow("incidents:write"))]
ProjectWriter = Annotated[Principal, Depends(allow("projects:write"))]
SAMPLES = Path(__file__).resolve().parents[3] / "seed" / "bug_tickets.json"


def project_out(p: CodeProject, can_write: bool) -> dict[str, Any]:
    return {
        "id": p.id,
        "name": p.name,
        "description": p.description,
        "source": p.source,
        "repository": p.repository,
        "branch": p.branch,
        "subdirectory": p.subdirectory,
        "opens_pull_requests": p.source == ProjectSource.GITHUB and can_write,
    }


@router.get("/projects")
async def list_projects(_: Reader, s: DbSession, c: Deps) -> dict[str, Any]:
    rows = await s.scalars(select(CodeProject).order_by(CodeProject.name))
    return {"items": [project_out(p, c.tool_deps.github.can_write) for p in rows]}


@router.get("/sandbox")
async def sandbox_status(_: Reader, c: Deps) -> dict[str, Any]:
    """Whether code can be run right now, and with which limits."""
    try:
        info = await c.tool_deps.sandbox.info()
    except IntegrationError as exc:
        return {"ready": False, "detail": exc.message, "limits": None}
    return {"ready": True, "detail": f"Docker {info['docker']}", "limits": info["limits"]}


@router.post("/projects", status_code=201)
async def add_project(body: ProjectBody, principal: ProjectWriter, c: Deps) -> dict[str, Any]:
    try:
        async with c.db.session() as s:
            project = CodeProject(source=ProjectSource.GITHUB, **body.model_dump())
            s.add(project)
            await s.flush()
            record_audit(
                s,
                actor=principal,
                action="project.create",
                resource_type="project",
                resource_id=project.id,
                details=body.model_dump(),
            )
    except IntegrityError as exc:
        raise ConflictError(f"There is already a project named {body.name}") from exc
    return project_out(project, c.tool_deps.github.can_write)


@router.put("/projects/{project_id}")
async def change_project(
    project_id: uuid.UUID, body: ProjectBody, principal: ProjectWriter, c: Deps
) -> dict[str, Any]:
    try:
        async with c.db.session() as s:
            project = await s.get(CodeProject, project_id)
            if project is None:
                raise NotFoundError("This project does not exist")
            if project.source == ProjectSource.SAMPLE:
                raise ConflictError("The sample project cannot be changed")
            for field, value in body.model_dump().items():
                setattr(project, field, value)
            record_audit(
                s,
                actor=principal,
                action="project.update",
                resource_type="project",
                resource_id=project.id,
                details=body.model_dump(),
            )
    except IntegrityError as exc:
        raise ConflictError(f"There is already a project named {body.name}") from exc
    return project_out(project, c.tool_deps.github.can_write)


@router.post("/bugs", status_code=201)
async def report_bug(body: BugCreate, principal: Writer, c: Deps) -> IncidentOut:
    async with c.db.session() as s:
        project = await s.get(CodeProject, body.project_id)
        if project is None:
            raise NotFoundError("This project does not exist")
    incident = await service.create(
        c.db,
        c.hub,
        principal,
        title=body.title,
        description=body.description,
        severity=body.severity,
        kind=TicketKind.BUG,
        project_id=body.project_id,
        bug={"steps": body.steps, "expected": body.expected, "actual": body.actual},
    )
    return incident_out(incident)


@lru_cache
def _samples() -> list[dict[str, Any]]:
    return json.loads(SAMPLES.read_text())


@router.get("/bugs/samples")
async def sample_tickets(_: Reader, s: DbSession, c: Deps) -> dict[str, Any]:
    """Tickets about the sample project, as a tester would write them. They do not say where the mistake is."""
    project = await s.scalar(select(CodeProject).where(CodeProject.source == ProjectSource.SAMPLE))
    if not c.settings.demo_mode or project is None:
        return {"items": []}
    return {"items": [{**t, "project_id": project.id} for t in _samples()]}
