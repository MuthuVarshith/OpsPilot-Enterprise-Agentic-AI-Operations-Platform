"""Every tool OpsPilot has. If it is not registered here, no agent can do it."""

from __future__ import annotations

import re
import uuid
from collections import defaultdict
from typing import Annotated, Any, Literal

from pydantic import BaseModel, Field
from sqlalchemy import select

from app.code.sandbox import SandboxResult
from app.core.errors import IntegrationError
from app.integrations.base import (
    ActionResult,
    ContainerList,
    DeploymentHistory,
    HealthResult,
    LogEntry,
    LogPage,
    MetricSeries,
    ServiceConfig,
    ServiceStatus,
)
from app.models import Incident, Service
from app.models.enums import DocumentCategory, IncidentStatus, IncidentType, Risk, Severity
from app.services import incidents as incident_service
from app.tools.base import NO_RETRY, RetryPolicy, ToolContext, ToolInput, ToolRegistry, ToolSpec
from app.tools.code import (
    Delivery,
    PullRequestInput,
    SandboxRunInput,
    open_pull_request,
    run_tests_in_sandbox,
)

ServiceName = Annotated[
    str, Field(pattern=r"^[a-z0-9][a-z0-9-]{0,62}$", description="Service name from the catalogue")
]
Minutes = Annotated[int, Field(ge=1, le=60, description="How far back to look, in minutes")]


async def _service(ctx: ToolContext, name: str) -> Service:
    async with ctx.deps.db.session() as s:
        found = await s.scalar(select(Service).where(Service.name == name))
        if found is None:
            known = ", ".join(await s.scalars(select(Service.name).order_by(Service.name)))
            raise IntegrationError(
                f"No service named {name}. Known services: {known}", code="unknown_service"
            )
        return found


# -- observability ---------------------------------------------------------------------------------------------


class SearchLogsInput(ToolInput):
    service: ServiceName | None = None
    level: Literal["INFO", "WARNING", "ERROR"] | None = None
    contains: str | None = Field(
        None, max_length=200, description="Plain text the message or exception must contain"
    )
    minutes: Minutes = 30
    limit: int = Field(20, ge=1, le=50)


async def _search_logs(ctx: ToolContext, a: SearchLogsInput) -> LogPage:
    if a.service:
        await _service(ctx, a.service)
    return await ctx.deps.hub.logs.search(a.service, a.level, a.contains, a.minutes, a.limit)


class ErrorGroupsInput(ToolInput):
    service: ServiceName | None = Field(None, description="Leave out to group errors across all services")
    minutes: Minutes = 30


class ErrorGroup(BaseModel):
    service: str
    exception: str | None
    count: int
    first_seen: str
    last_seen: str
    versions: list[str]
    paths: list[str]
    sample: str


class ErrorGroups(BaseModel):
    total_errors: int
    analysed: int
    groups: list[ErrorGroup]


def _fingerprint(e: LogEntry) -> tuple[str, str]:
    return e.service, e.exception or re.sub(r"\d+(\.\d+)?", "N", e.message)[:120]


async def _error_groups(ctx: ToolContext, a: ErrorGroupsInput) -> ErrorGroups:
    if a.service:
        await _service(ctx, a.service)
    page = await ctx.deps.hub.logs.search(a.service, "ERROR", None, a.minutes, 1000)
    groups: dict[tuple[str, str], list[LogEntry]] = defaultdict(list)
    for entry in page.entries:
        groups[_fingerprint(entry)].append(entry)
    return ErrorGroups(
        total_errors=page.total,
        analysed=len(page.entries),
        groups=[
            ErrorGroup(
                service=items[0].service,
                exception=items[0].exception,
                count=len(items),
                first_seen=min(e.timestamp for e in items),
                last_seen=max(e.timestamp for e in items),
                versions=sorted({e.version for e in items if e.version}),
                paths=sorted({e.path for e in items if e.path}),
                sample=items[0].message,
            )
            for items in sorted(groups.values(), key=len, reverse=True)[:10]
        ],
    )


class ServiceWindowInput(ToolInput):
    service: ServiceName
    minutes: Minutes = 30


async def _metrics(ctx: ToolContext, a: ServiceWindowInput) -> MetricSeries:
    await _service(ctx, a.service)
    series = await ctx.deps.hub.metrics.query(a.service, a.minutes)
    if len(series.points) > 20:  # enough for a chart and a trend, without filling the model's context
        step = (len(series.points) - 1) / 19
        series.points = [series.points[round(i * step)] for i in range(20)]
    return series


class ServiceInput(ToolInput):
    service: ServiceName


async def _health(ctx: ToolContext, a: ServiceInput) -> HealthResult:
    service = await _service(ctx, a.service)
    return await ctx.deps.hub.health.health(service.name, service.health_url)


# -- infrastructure --------------------------------------------------------------------------------------------


async def _status(ctx: ToolContext, a: ServiceInput) -> ServiceStatus:
    await _service(ctx, a.service)
    return await ctx.deps.hub.infrastructure.status(a.service)


class DependencyState(BaseModel):
    service: str
    relation: Literal["depends_on", "used_by"]
    state: str
    detail: str


class DependencyMap(BaseModel):
    service: str
    dependencies: list[DependencyState]


async def _dependencies(ctx: ToolContext, a: ServiceInput) -> DependencyMap:
    service = await _service(ctx, a.service)
    async with ctx.deps.db.session() as s:
        users = (
            await s.scalars(select(Service).where(Service.dependencies.any(Service.id == service.id)))
        ).all()
    out: list[DependencyState] = []
    for relation, others in (("depends_on", service.dependencies), ("used_by", users)):
        for other in others:
            try:
                health = await ctx.deps.hub.health.health(other.name, other.health_url)
                state, detail = health.status, health.detail
            except IntegrationError as exc:
                state, detail = "unknown", exc.message
            out.append(DependencyState(service=other.name, relation=relation, state=state, detail=detail))
    return DependencyMap(service=service.name, dependencies=out)


async def _deployments(ctx: ToolContext, a: ServiceInput) -> DeploymentHistory:
    await _service(ctx, a.service)
    return await ctx.deps.hub.infrastructure.deployments(a.service)


async def _config(ctx: ToolContext, a: ServiceInput) -> ServiceConfig:
    await _service(ctx, a.service)
    return await ctx.deps.hub.infrastructure.config(a.service)


async def _containers(ctx: ToolContext, a: ServiceInput) -> ContainerList:
    await _service(ctx, a.service)
    return await ctx.deps.hub.infrastructure.containers(a.service)


async def _restart(ctx: ToolContext, a: ServiceInput) -> ActionResult:
    await _service(ctx, a.service)
    return await ctx.deps.hub.infrastructure.restart(a.service, ctx.actor)


class RollbackInput(ServiceInput):
    target_version: str = Field(
        min_length=1, max_length=100, description="The exact earlier version, from the deployment history"
    )


async def _rollback(ctx: ToolContext, a: RollbackInput) -> ActionResult:
    await _service(ctx, a.service)
    return await ctx.deps.hub.infrastructure.rollback(a.service, a.target_version, ctx.actor)


class ScaleInput(ServiceInput):
    replicas: int = Field(ge=1, le=50)


async def _scale(ctx: ToolContext, a: ScaleInput) -> ActionResult:
    await _service(ctx, a.service)
    return await ctx.deps.hub.infrastructure.scale(a.service, a.replicas, ctx.actor)


class ConfigInput(ServiceInput):
    key: str = Field(pattern=r"^[A-Z][A-Z0-9_]{1,63}$", description="An existing setting of the service")
    value: str = Field(min_length=1, max_length=200)


async def _update_config(ctx: ToolContext, a: ConfigInput) -> ActionResult:
    await _service(ctx, a.service)
    return await ctx.deps.hub.infrastructure.update_config(a.service, a.key, a.value, ctx.actor)


# -- knowledge -------------------------------------------------------------------------------------------------


class SearchDocsInput(ToolInput):
    query: str = Field(min_length=3, max_length=500)
    categories: list[DocumentCategory] | None = Field(
        None, description="Limit the search to these kinds of document"
    )
    limit: int = Field(4, ge=1, le=10)


class DocumentPassage(BaseModel):
    chunk_id: uuid.UUID
    document: str
    title: str
    category: str
    version: int
    heading: str | None
    page: int | None
    reference: str
    similarity: float | None
    passage: str


class DocumentPassages(BaseModel):
    query: str
    results: list[DocumentPassage]


async def _search(ctx: ToolContext, query: str, categories: list[str] | None, limit: int) -> DocumentPassages:
    hits = await ctx.deps.knowledge.search(query, categories=categories, limit=limit)
    return DocumentPassages(
        query=query,
        results=[
            DocumentPassage(
                chunk_id=h.chunk_id,
                document=h.filename,
                title=h.title,
                category=h.category,
                version=h.version,
                heading=h.heading,
                page=h.page,
                reference=h.reference,
                similarity=h.similarity,
                passage=h.content,
            )
            for h in hits
        ],
    )


async def _search_docs(ctx: ToolContext, a: SearchDocsInput) -> DocumentPassages:
    guides = [c.value for c in DocumentCategory if c is not DocumentCategory.INCIDENT_REPORT]
    return await _search(ctx, a.query, [c.value for c in a.categories] if a.categories else guides, a.limit)


class SimilarIncidentsInput(ToolInput):
    query: str = Field(min_length=3, max_length=500, description="Symptoms or error text")
    limit: int = Field(3, ge=1, le=10)


async def _similar(ctx: ToolContext, a: SimilarIncidentsInput) -> DocumentPassages:
    return await _search(ctx, a.query, [DocumentCategory.INCIDENT_REPORT], a.limit)


class ChunkInput(ToolInput):
    chunk_id: uuid.UUID


class ChunkText(BaseModel):
    chunk_id: uuid.UUID
    document: str
    heading: str | None
    page: int | None
    text: str


async def _chunk(ctx: ToolContext, a: ChunkInput) -> ChunkText:
    found, near = await ctx.deps.knowledge.get_chunk(a.chunk_id)
    return ChunkText(
        chunk_id=found.id,
        document=found.document.filename,
        heading=found.heading,
        page=found.page,
        text="\n\n".join(c.content for c in near),
    )


# -- ticketing -------------------------------------------------------------------------------------------------


class IncidentView(BaseModel):
    id: uuid.UUID
    reference: str
    title: str
    description: str
    status: str
    severity: str | None
    incident_type: str | None
    environment: str | None
    service: str | None
    external_ref: str | None


def _view(i: Incident) -> IncidentView:
    return IncidentView(
        id=i.id,
        reference=i.reference,
        title=i.title,
        description=i.description,
        status=i.status,
        severity=i.severity,
        incident_type=i.incident_type,
        environment=i.environment,
        service=i.service.name if i.service else None,
        external_ref=i.external_ref,
    )


class CreateIncidentInput(ToolInput):
    title: str = Field(min_length=5, max_length=300)
    description: str = Field(min_length=10, max_length=20_000)
    severity: Severity | None = None
    service: ServiceName | None = None


async def _create_incident(ctx: ToolContext, a: CreateIncidentInput) -> IncidentView:
    return _view(
        await incident_service.create(
            ctx.deps.db,
            ctx.deps.hub,
            ctx.principal,
            title=a.title,
            description=a.description,
            severity=a.severity,
            service=a.service,
            source="tool",
        )
    )


class IncidentInput(ToolInput):
    incident_id: uuid.UUID


async def _read_incident(ctx: ToolContext, a: IncidentInput) -> IncidentView:
    async with ctx.deps.db.session() as s:
        return _view(await incident_service.get(s, a.incident_id))


class UpdateIncidentInput(IncidentInput):
    severity: Severity | None = None
    incident_type: IncidentType | None = None
    environment: str | None = Field(None, max_length=40)
    service: ServiceName | None = None


async def _update_incident(ctx: ToolContext, a: UpdateIncidentInput) -> IncidentView:
    changes = a.model_dump(exclude={"incident_id"}, exclude_none=True)
    return _view(
        await incident_service.update(
            ctx.deps.db, ctx.principal, a.incident_id, changes, actor_label=ctx.agent
        )
    )


class CommentInput(IncidentInput):
    body: str = Field(min_length=1, max_length=20_000)


class TicketChange(BaseModel):
    incident: str
    detail: str
    mirrored_to: str | None = None


async def _comment(ctx: ToolContext, a: CommentInput) -> TicketChange:
    incident, mirrored = await incident_service.comment(
        ctx.deps.db,
        ctx.deps.hub,
        ctx.principal,
        a.incident_id,
        a.body,
        author_label="OpsPilot" if ctx.agent else None,
    )
    return TicketChange(incident=incident.reference, detail="Comment added", mirrored_to=mirrored)


class StatusInput(IncidentInput):
    status: IncidentStatus
    resolution: str | None = Field(None, max_length=5000)


async def _set_status(ctx: ToolContext, a: StatusInput) -> TicketChange:
    incident, mirrored = await incident_service.set_status(
        ctx.deps.db, ctx.deps.hub, ctx.principal, a.incident_id, a.status, a.resolution
    )
    return TicketChange(
        incident=incident.reference, detail=f"Status is now {incident.status}", mirrored_to=mirrored
    )


def build_registry() -> ToolRegistry:
    registry = ToolRegistry()

    def add(
        name: str,
        category: str,
        description: str,
        i: Any,
        o: Any,
        permission: str,
        risk: Risk,
        handler: Any,
        capability: str | None = None,
        **extra: Any,
    ) -> None:
        registry.register(
            ToolSpec(name, category, description, i, o, permission, risk, handler, capability, **extra)
        )

    read, low, sensitive = Risk.READ_ONLY, Risk.LOW_RISK, Risk.SENSITIVE
    observe, infra = "tools:observe", "tools:infrastructure"

    add(
        "search_logs",
        "observability",
        "Search application logs, newest first. Filter by service, level, text and time.",
        SearchLogsInput,
        LogPage,
        observe,
        read,
        _search_logs,
        "logs",
    )
    add(
        "get_error_groups",
        "observability",
        "Group ERROR logs by exception, with counts, first and last time seen, versions and paths. Start here for errors.",
        ErrorGroupsInput,
        ErrorGroups,
        observe,
        read,
        _error_groups,
        "logs",
    )
    add(
        "query_metrics",
        "observability",
        "CPU, memory, traffic, latency, error rate and service-specific gauges over time, with a summary for each.",
        ServiceWindowInput,
        MetricSeries,
        observe,
        read,
        _metrics,
        "metrics",
    )
    add(
        "check_api_health",
        "observability",
        "Call a service's health endpoint and report its status and its own checks.",
        ServiceInput,
        HealthResult,
        observe,
        read,
        _health,
        "health",
    )
    add(
        "get_service_status",
        "infrastructure",
        "Availability, version, ready replicas, replica limit and restarts.",
        ServiceInput,
        ServiceStatus,
        infra,
        read,
        _status,
        "infrastructure",
    )
    add(
        "get_service_dependencies",
        "infrastructure",
        "What a service depends on, what uses it, and the health of each.",
        ServiceInput,
        DependencyMap,
        infra,
        read,
        _dependencies,
        "health",
    )
    add(
        "get_deployments",
        "infrastructure",
        "Deployment history with versions, times, authors and summaries.",
        ServiceInput,
        DeploymentHistory,
        infra,
        read,
        _deployments,
        "infrastructure",
    )
    add(
        "get_service_config",
        "infrastructure",
        "Current settings of a service and recent changes to them.",
        ServiceInput,
        ServiceConfig,
        infra,
        read,
        _config,
        "infrastructure",
    )
    add(
        "get_container_health",
        "infrastructure",
        "State, restarts and resource use of each container.",
        ServiceInput,
        ContainerList,
        infra,
        read,
        _containers,
        "infrastructure",
    )

    act = {"retry": NO_RETRY, "timeout_seconds": 60.0}
    add(
        "restart_service",
        "action",
        "Rolling restart. Clears in-memory state such as connections and caches.",
        ServiceInput,
        ActionResult,
        "actions:restart",
        sensitive,
        _restart,
        "infrastructure",
        **act,
    )
    add(
        "rollback_deployment",
        "action",
        "Return a service to an earlier version.",
        RollbackInput,
        ActionResult,
        "actions:rollback",
        sensitive,
        _rollback,
        "infrastructure",
        **act,
    )
    add(
        "scale_service",
        "action",
        "Set the number of replicas, up to the service's limit.",
        ScaleInput,
        ActionResult,
        "actions:scale",
        sensitive,
        _scale,
        "infrastructure",
        **act,
    )
    add(
        "update_service_config",
        "action",
        "Change one existing setting. The service restarts to load it.",
        ConfigInput,
        ActionResult,
        "actions:configure",
        sensitive,
        _update_config,
        "infrastructure",
        **act,
    )

    add(
        "search_documentation",
        "knowledge",
        "Search guides, runbooks and API, database and authentication documentation.",
        SearchDocsInput,
        DocumentPassages,
        "knowledge:read",
        read,
        _search_docs,
        timeout_seconds=60.0,
    )
    add(
        "find_similar_incidents",
        "knowledge",
        "Search reports of incidents that were resolved before.",
        SimilarIncidentsInput,
        DocumentPassages,
        "knowledge:read",
        read,
        _similar,
        timeout_seconds=60.0,
    )
    add(
        "get_document_chunk",
        "knowledge",
        "Read a passage together with the text around it.",
        ChunkInput,
        ChunkText,
        "knowledge:read",
        read,
        _chunk,
    )

    write = {"retry": NO_RETRY}
    add(
        "create_incident",
        "ticketing",
        "Create an incident.",
        CreateIncidentInput,
        IncidentView,
        "incidents:write",
        low,
        _create_incident,
        "ticketing",
        **write,
    )
    add(
        "read_incident",
        "ticketing",
        "Read one incident.",
        IncidentInput,
        IncidentView,
        "incidents:read",
        read,
        _read_incident,
    )
    add(
        "update_incident",
        "ticketing",
        "Set severity, type, environment or service of an incident.",
        UpdateIncidentInput,
        IncidentView,
        "incidents:write",
        low,
        _update_incident,
    )
    add(
        "add_incident_comment",
        "ticketing",
        "Add a comment to an incident.",
        CommentInput,
        TicketChange,
        "incidents:write",
        low,
        _comment,
        "ticketing",
        **write,
    )
    add(
        "change_incident_status",
        "ticketing",
        "Move an incident to another status.",
        StatusInput,
        TicketChange,
        "incidents:write",
        low,
        _set_status,
        "ticketing",
        **write,
    )
    add(
        "run_tests_in_sandbox",
        "code",
        "Run a project's tests in a throwaway container without network access.",
        SandboxRunInput,
        SandboxResult,
        "code:run",
        low,
        run_tests_in_sandbox,
        timeout_seconds=285.0,
        retry=RetryPolicy(attempts=2, delay_seconds=2),
    )
    add(
        "open_pull_request",
        "code",
        "Open a pull request with a tested fix and its new test. It is never merged by OpsPilot.",
        PullRequestInput,
        Delivery,
        "actions:pull_request",
        Risk.SENSITIVE,
        open_pull_request,
        timeout_seconds=90.0,
        retry=NO_RETRY,
    )
    return registry
