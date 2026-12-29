"""Integrations, tools, audit log, metrics, system information and demo scenarios."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Query
from sqlalchemy import func, select

from app.api.deps import AnyUser, DbSession, Deps, PageArgs, allow
from app.core.errors import (
    ConflictError,
    IntegrationError,
    InvalidInputError,
    NotFoundError,
    PermissionDeniedError,
)
from app.models import AuditEvent, Incident, IntegrationConfiguration, Service, Workflow
from app.models.base import utcnow
from app.models.enums import ACTIVE_WORKFLOW, Risk, TicketKind
from app.schemas.api import IntegrationPatch, ScenarioStarted, ServiceBody, ToolRunBody
from app.security.principal import Principal
from app.services import incidents, metrics
from app.services.audit import record_audit
from app.tools.base import ToolContext

router = APIRouter()
IntegrationReader = Annotated[Principal, Depends(allow("integrations:read"))]
IntegrationWriter = Annotated[Principal, Depends(allow("integrations:write"))]
Observer = Annotated[Principal, Depends(allow("tools:observe"))]


# -- integrations ----------------------------------------------------------------------------------------------


@router.get("/integrations", tags=["integrations"])
async def list_integrations(_: IntegrationReader, s: DbSession, c: Deps) -> dict[str, Any]:
    saved = {r.capability: r for r in await s.scalars(select(IntegrationConfiguration))}
    items = []
    for cap in c.hub.capabilities.values():
        row = saved.get(cap.name)
        items.append(
            {
                "capability": cap.name,
                "label": cap.label,
                "adapter": c.hub.selected(cap.name),
                "options": [
                    {
                        "name": o.name,
                        "label": o.label,
                        "mode": o.mode,
                        "missing_settings": c.hub.missing_settings(cap.name, o.name),
                    }
                    for o in cap.options.values()
                ],
                "last_check": {
                    "ok": row.last_check_ok,
                    "detail": row.last_check_detail,
                    "at": row.last_checked_at,
                }
                if row and row.last_checked_at
                else None,
            }
        )
    return {"items": items}


async def _configuration(s: DbSession, c: Deps, capability: str) -> IntegrationConfiguration:
    if capability not in c.hub.capabilities:
        raise NotFoundError("There is no such integration")
    row = await s.scalar(
        select(IntegrationConfiguration).where(IntegrationConfiguration.capability == capability)
    )
    if row is None:
        row = IntegrationConfiguration(capability=capability, adapter=c.hub.selected(capability))
        s.add(row)
    return row


@router.patch("/integrations/{capability}", tags=["integrations"])
async def change_integration(
    capability: str, body: IntegrationPatch, principal: IntegrationWriter, c: Deps
) -> dict[str, Any]:
    async with c.db.session() as s:
        row = await _configuration(s, c, capability)
        if missing := c.hub.missing_settings(capability, body.adapter):
            raise ConflictError(
                f"Set {', '.join(missing)} on the server first", code="integration_not_configured"
            )
        before, row.adapter, row.updated_by = row.adapter, body.adapter, principal.user_id
        row.last_check_ok = row.last_check_detail = row.last_checked_at = None
        record_audit(
            s,
            actor=principal,
            action="integration.change",
            resource_type="integration",
            resource_id=capability,
            details={"before": before, "after": body.adapter},
        )
    c.hub.select(capability, body.adapter)
    return {"capability": capability, "adapter": body.adapter}


@router.post("/integrations/{capability}/test", tags=["integrations"])
async def test_integration(capability: str, _: IntegrationWriter, c: Deps) -> dict[str, Any]:
    async with c.db.session() as s:
        row = await _configuration(s, c, capability)
        try:
            result = await c.hub.adapter(capability).check()
            row.last_check_ok, row.last_check_detail = result.ok, result.detail
        except IntegrationError as exc:
            row.last_check_ok, row.last_check_detail = False, exc.message
        row.last_checked_at = utcnow()
        return {"ok": row.last_check_ok, "detail": row.last_check_detail, "at": row.last_checked_at}


@router.get("/tools", tags=["tools"])
async def list_tools(principal: IntegrationReader, c: Deps) -> dict[str, Any]:
    return {
        "items": [
            {
                "name": t.name,
                "category": t.category,
                "description": t.description,
                "permission": t.permission,
                "risk": t.risk,
                "requires_approval": t.risk is Risk.SENSITIVE,
                "allowed_for_you": principal.can(t.permission),
                "timeout_seconds": t.timeout_seconds,
                "max_attempts": t.retry.attempts,
                "input_schema": t.input_model.model_json_schema(),
            }
            for t in c.registry.all()
        ]
    }


@router.post("/tools/{name}/run", tags=["tools"])
async def run_tool(name: str, body: ToolRunBody, principal: AnyUser, c: Deps) -> dict[str, Any]:
    """Run a read-only or low-risk tool by hand. Sensitive tools only run inside an approved plan."""
    spec = c.registry.get(name)
    if spec and spec.risk is Risk.SENSITIVE:
        raise PermissionDeniedError(
            "Sensitive tools only run from an approved remediation plan", code="approval_required"
        )
    result = await c.executor.execute(name, body.arguments, ToolContext(c.tool_deps, principal))
    return {
        "ok": result.ok,
        "output": result.output,
        "error": result.error,
        "error_code": result.error_code,
        "mode": result.mode,
    }


@router.get("/services", tags=["services"])
async def list_services(_: Observer, s: DbSession, c: Deps) -> dict[str, Any]:
    items = []
    for x in await s.scalars(select(Service).order_by(Service.name)):
        try:
            health = await c.hub.health.health(x.name, x.health_url)
            state, detail = health.status, health.detail
        except IntegrationError as exc:
            state, detail = "unknown", exc.message
        items.append(
            {
                "name": x.name,
                "kind": x.kind,
                "description": x.description,
                "owner_team": x.owner_team,
                "environment": x.environment,
                "depends_on": [d.name for d in x.dependencies],
                "state": state,
                "detail": detail,
            }
        )
    return {"items": items, "mode": c.hub.health.mode}


@router.put("/services/{name}", tags=["services"])
async def save_service(
    name: Annotated[str, Path(pattern=r"^[a-z0-9][a-z0-9-]{0,62}$")],
    body: ServiceBody,
    principal: IntegrationWriter,
    s: DbSession,
) -> dict[str, str]:
    """Add a service to the catalogue, or change it. Agents can only look at and act on services listed here."""
    wanted = set(body.depends_on)
    known = {x.name: x for x in await s.scalars(select(Service).where(Service.name.in_(wanted | {name})))}
    if name in wanted or (missing := wanted - known.keys()):
        problem = (
            "A service cannot depend on itself"
            if name in wanted
            else f"Unknown services: {', '.join(sorted(missing))}"
        )
        raise InvalidInputError(problem)
    service = known.get(name) or Service(name=name)
    for field, value in body.model_dump(exclude={"depends_on"}).items():
        setattr(service, field, value)
    service.dependencies = [known[d] for d in sorted(wanted)]
    s.add(service)
    record_audit(
        s,
        actor=principal,
        action="service.save",
        resource_type="service",
        resource_id=name,
        details=body.model_dump(),
    )
    await s.commit()
    return {"name": name}


# -- audit and metrics -----------------------------------------------------------------------------------------


@router.get("/audit-logs", tags=["audit"])
async def list_audit(
    _: Annotated[Principal, Depends(allow("audit:read"))],
    s: DbSession,
    page: PageArgs,
    action: str | None = None,
    actor: str | None = None,
    outcome: str | None = None,
    workflow_id: uuid.UUID | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
) -> dict[str, Any]:
    query = select(AuditEvent)
    if action:
        query = query.where(AuditEvent.action.startswith(action, autoescape=True))
    if actor:
        query = query.where(AuditEvent.actor_label.icontains(actor, autoescape=True))
    if outcome:
        query = query.where(AuditEvent.outcome == outcome)
    if workflow_id:
        query = query.where(AuditEvent.workflow_id == workflow_id)
    if since:
        query = query.where(AuditEvent.created_at >= since)
    if until:
        query = query.where(AuditEvent.created_at < until)
    total = await s.scalar(select(func.count()).select_from(query.subquery()))
    rows = await s.scalars(
        query.order_by(AuditEvent.created_at.desc(), AuditEvent.id).limit(page.limit).offset(page.offset)
    )
    return {
        "items": [
            {
                "id": r.id,
                "created_at": r.created_at,
                "actor": r.actor_label,
                "action": r.action,
                "outcome": r.outcome,
                "resource_type": r.resource_type,
                "resource_id": r.resource_id,
                "workflow_id": r.workflow_id,
                "correlation_id": r.correlation_id,
                "details": r.details,
            }
            for r in rows
        ],
        "total": total,
        "limit": page.limit,
        "offset": page.offset,
    }


@router.get("/metrics/overview", tags=["metrics"])
async def metrics_overview(
    _: Annotated[Principal, Depends(allow("incidents:read"))],
    c: Deps,
    days: Annotated[int, Query(ge=1, le=90)] = 14,
) -> dict[str, Any]:
    return await metrics.overview(c.db, days)


# -- system ----------------------------------------------------------------------------------------------------


@router.get("/system", tags=["system"])
async def system_info(_: AnyUser, c: Deps) -> dict[str, Any]:
    s = c.settings
    return {
        "environment": s.environment,
        "demo_mode": s.demo_mode,
        "llm": {
            "notice": c.llm.notice,
            "free_models_only": s.llm_free_models_only,
            "providers": [
                {
                    **{f: getattr(i, f) for f in i.__dataclass_fields__},
                    "role": "primary" if n == 0 else "fallback",
                }
                for n, i in enumerate(p.get_model_info() for p in c.llm.providers)
            ],
            "credentials": {"gemini": s.gemini_api_key is not None, "nvidia": s.nvidia_api_key is not None},
        },
        "embeddings": {
            "backend": s.embedding_backend,
            "model": s.embedding_model if s.embedding_backend != "hashing" else None,
            "dimension": s.embedding_dimension,
            **c.knowledge_state,
        },
        "limits": {
            "agent_max_steps": s.agent_max_steps,
            "max_investigation_rounds": s.max_investigation_rounds,
            "max_remediation_attempts": s.max_remediation_attempts,
            "node_timeout_seconds": s.node_timeout_seconds,
            "workflow_timeout_seconds": s.workflow_timeout_seconds,
            "approval_ttl_minutes": s.approval_ttl_minutes,
            "approval_require_separation": s.approval_require_separation,
        },
    }


@router.post("/system/llm-check", tags=["system"])
async def check_llm(_: IntegrationWriter, c: Deps) -> dict[str, Any]:
    out = []
    for provider in c.llm.providers:
        status = await provider.health_check()
        out.append(
            {
                "provider": provider.name,
                "model": provider.model,
                "ok": status.ok,
                "detail": status.detail,
                "latency_ms": status.latency_ms,
            }
        )
    return {"items": out}


# -- demo ------------------------------------------------------------------------------------------------------


def _demo_only(c: Deps) -> None:
    if not c.settings.demo_mode:
        raise NotFoundError("Demo scenarios are turned off")


@router.get("/demo/scenarios", tags=["demo"], dependencies=[Depends(_demo_only)])
async def list_scenarios(_: Observer, c: Deps) -> Any:
    return await c.hub.lab.call("GET", "/scenarios")


async def _no_active_workflow(s: DbSession) -> None:
    active = await s.scalar(
        select(Workflow)
        .where(
            Workflow.status.in_(ACTIVE_WORKFLOW),
            Workflow.incident.has(Incident.kind == TicketKind.INCIDENT),
        )
        .limit(1)
    )
    if active:
        raise ConflictError(
            f"{active.incident.reference} is still being investigated in the simulator. Finish or cancel it first",
            code="simulator_busy",
        )


@router.post(
    "/demo/scenarios/{scenario}/start", status_code=201, tags=["demo"], dependencies=[Depends(_demo_only)]
)
async def start_scenario(
    scenario: str,
    principal: Annotated[Principal, Depends(allow("workflows:run"))],
    s: DbSession,
    c: Deps,
    investigate: bool = True,
) -> ScenarioStarted:
    """Put a fault into the simulator, open a ticket the way a user would describe it, and start the investigation."""
    principal.require("incidents:write")
    await _no_active_workflow(s)
    known = {x["id"] for x in (await c.hub.lab.call("GET", "/scenarios"))["items"]}
    if scenario not in known:
        raise NotFoundError("There is no such scenario")
    fault = await c.hub.lab.call("POST", f"/scenarios/{scenario}/start")
    # Only the user's description goes on the ticket. Which fault was injected is not passed to any agent.
    incident = await incidents.create(
        c.db, c.hub, principal, title=fault["title"], description=fault["description"], source="demo"
    )
    workflow_id = await c.workflows.investigate(principal, incident.id) if investigate else None
    return ScenarioStarted(incident_id=incident.id, workflow_id=workflow_id)


@router.post("/demo/reset", tags=["demo"], dependencies=[Depends(_demo_only)])
async def reset_lab(_: Annotated[Principal, Depends(allow("workflows:run"))], s: DbSession, c: Deps) -> Any:
    await _no_active_workflow(s)
    return await c.hub.lab.call("POST", "/reset")
