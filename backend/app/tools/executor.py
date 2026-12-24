"""The only route from a proposed tool call to a real one."""

from __future__ import annotations

import asyncio
import hashlib
import json
import time
import uuid
from typing import Any

from pydantic import BaseModel, ValidationError
from sqlalchemy import func, select

from app.core.errors import AppError, IntegrationError
from app.core.redaction import redact
from app.database.session import Database
from app.models import ApprovalRequest, ToolDefinition, ToolExecution, User
from app.models.base import utcnow
from app.models.enums import ApprovalStatus, DataMode, ExecutionStatus, Risk
from app.observability.logging import get_logger
from app.observability.tracing import span
from app.services.audit import record_audit
from app.services.events import EventBus
from app.tools.base import ToolContext, ToolRegistry, ToolResult, ToolSpec

log = get_logger(__name__)


class DeniedError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code, self.message = code, message


def arguments_hash(tool: str, arguments: dict[str, Any]) -> str:
    canonical = json.dumps(
        {"tool": tool, "arguments": arguments}, sort_keys=True, separators=(",", ":"), default=str
    )
    return hashlib.sha256(canonical.encode()).hexdigest()


def validation_message(exc: ValidationError) -> str:
    return "; ".join(f"{'.'.join(map(str, e['loc'])) or 'arguments'}: {e['msg']}" for e in exc.errors()[:6])


class ToolExecutor:
    def __init__(
        self, registry: ToolRegistry, db: Database, events: EventBus, *, require_separation: bool = True
    ) -> None:
        self.registry, self._db, self._events = registry, db, events
        self._require_separation = require_separation

    async def execute(
        self,
        name: str,
        arguments: dict[str, Any],
        ctx: ToolContext,
        *,
        allowed: frozenset[str] | None = None,
        approval_id: uuid.UUID | None = None,
    ) -> ToolResult:
        """Never raises for a refused or failed call. The caller gets a result that says what happened."""
        spec = self.registry.get(name)
        parsed: BaseModel | None = None
        denied: DeniedError | None = None
        try:
            parsed = self._validate(spec, name, arguments, ctx, allowed, approval_id)
        except DeniedError as exc:
            denied = exc
        clean = parsed.model_dump(mode="json") if parsed else arguments

        execution, prior = await self._open(spec, name, clean, ctx, approval_id, denied)
        if prior is not None:
            return prior
        await self._emit(ctx, "tool.started", execution)
        if execution.status == ExecutionStatus.DENIED or spec is None or parsed is None:
            await self._emit(ctx, "tool.finished", execution)
            return self._result(execution)

        started = time.monotonic()
        with span("tool.execute", tool=name, risk=spec.risk.value, workflow_id=ctx.workflow_id):
            try:
                await self._run(spec, parsed, ctx, execution)
            except asyncio.CancelledError:
                # An action interrupted half-way may or may not have taken effect. Say so instead of guessing.
                sensitive = spec.risk is Risk.SENSITIVE
                execution.status = ExecutionStatus.UNKNOWN if sensitive else ExecutionStatus.CANCELLED
                execution.error_code, execution.error = "cancelled", "Interrupted before the result was known"
                await asyncio.shield(self._close(spec, execution, ctx, started))
                raise
        await self._close(spec, execution, ctx, started)
        await self._emit(ctx, "tool.finished", execution)
        return self._result(execution)

    # -- checks ------------------------------------------------------------------------------------------------

    @staticmethod
    def _validate(
        spec: ToolSpec | None,
        name: str,
        arguments: dict[str, Any],
        ctx: ToolContext,
        allowed: frozenset[str] | None,
        approval_id: uuid.UUID | None,
    ) -> BaseModel:
        if spec is None:
            raise DeniedError("unknown_tool", f"There is no tool named {name}")
        if allowed is not None and name not in allowed:
            raise DeniedError("tool_not_allowed", f"This agent may not use {name}")
        if not ctx.principal.can(spec.permission):
            raise DeniedError("permission_denied", f"{ctx.principal.email} does not hold '{spec.permission}'")
        try:
            parsed = spec.input_model.model_validate(arguments)
        except ValidationError as exc:
            raise DeniedError("invalid_arguments", validation_message(exc)) from exc
        if spec.risk is Risk.SENSITIVE and approval_id is None:
            raise DeniedError("approval_required", f"{name} is a sensitive action and has no approval")
        return parsed

    async def _open(
        self,
        spec: ToolSpec | None,
        name: str,
        arguments: dict[str, Any],
        ctx: ToolContext,
        approval_id: uuid.UUID | None,
        denied: DeniedError | None,
    ) -> tuple[ToolExecution, ToolResult | None]:
        """Record the attempt, and for sensitive tools use up the approval in the same transaction."""
        async with self._db.session() as s:
            if ctx.workflow_id:
                await s.execute(select(func.pg_advisory_xact_lock(func.hashtext(str(ctx.workflow_id)))))
            used: uuid.UUID | None = None
            if denied is None and spec and spec.risk is Risk.SENSITIVE:
                previous = await s.scalar(
                    select(ToolExecution).where(ToolExecution.approval_request_id == approval_id)
                )
                if previous is not None and previous.workflow_id == ctx.workflow_id:
                    # A resumed workflow replays its last step. The action must not run a second time.
                    if previous.status == ExecutionStatus.RUNNING:
                        previous.status = ExecutionStatus.UNKNOWN
                        previous.error_code = "interrupted"
                        previous.error = (
                            "OpsPilot stopped while this action was running, so its result is unknown"
                        )
                    return previous, self._result(previous)
                try:
                    await self._consume(s, spec, arguments, ctx, approval_id)
                    used = approval_id
                except DeniedError as exc:
                    denied = exc
            count = 0
            if ctx.workflow_id:
                count = (
                    await s.scalar(
                        select(func.count())
                        .select_from(ToolExecution)
                        .where(ToolExecution.workflow_id == ctx.workflow_id)
                    )
                    or 0
                )
            execution = ToolExecution(
                workflow_id=ctx.workflow_id,
                agent_execution_id=ctx.agent_execution_id,
                requested_by_id=ctx.principal.user_id,
                tool_definition_id=await s.scalar(
                    select(ToolDefinition.id).where(ToolDefinition.name == name)
                ),
                approval_request_id=used,
                tool_name=name[:80],
                ref=f"T{count + 1}" if ctx.workflow_id else f"M{uuid.uuid4().hex[:8].upper()}",
                arguments=redact(arguments),
                status=ExecutionStatus.DENIED if denied else ExecutionStatus.RUNNING,
                started_at=utcnow(),
            )
            if denied:
                execution.error_code, execution.error = denied.code, denied.message
                execution.finished_at, execution.duration_ms = execution.started_at, 0
                record_audit(
                    s,
                    actor=ctx.principal,
                    action=f"tool.{name[:80]}",
                    resource_type="tool",
                    resource_id=name[:80],
                    outcome="denied",
                    workflow_id=ctx.workflow_id,
                    details={
                        "code": denied.code,
                        "reason": denied.message,
                        "agent": ctx.agent,
                        "arguments": arguments,
                    },
                )
                log.warning("tool_denied", tool=name, code=denied.code)
            s.add(execution)
        return execution, None

    async def _consume(
        self,
        s: Any,
        spec: ToolSpec,
        arguments: dict[str, Any],
        ctx: ToolContext,
        approval_id: uuid.UUID | None,
    ) -> None:
        request = await s.scalar(
            select(ApprovalRequest)
            .where(ApprovalRequest.id == approval_id)
            .with_for_update(of=ApprovalRequest)
        )
        if request is None or request.workflow_id != ctx.workflow_id:
            raise DeniedError("approval_required", "No approval for this action exists in this workflow")
        if (
            request.status != ApprovalStatus.APPROVED
            or request.decision is None
            or not request.decision.approved
        ):
            raise DeniedError("approval_required", f"The approval request is {request.status}")
        if request.expires_at <= utcnow():
            request.status = ApprovalStatus.EXPIRED
            raise DeniedError("approval_expired", "The approval expired before the action ran")
        if request.arguments_hash != arguments_hash(spec.name, arguments):
            raise DeniedError("approval_mismatch", "The approval was given for different arguments")
        approver: User = request.decision.decided_by
        if not approver.is_active or "approvals:decide" not in approver.permission_codes:
            raise DeniedError("approver_not_authorised", "The approver may no longer approve actions")
        if self._require_separation and approver.id == request.requested_by_id:
            raise DeniedError("separation_of_duties", "The requester cannot approve their own action")
        request.status = ApprovalStatus.CONSUMED

    # -- running -----------------------------------------------------------------------------------------------

    async def _run(
        self, spec: ToolSpec, parsed: BaseModel, ctx: ToolContext, execution: ToolExecution
    ) -> None:
        for attempt in range(1, spec.retry.attempts + 1):
            execution.attempts = attempt
            transient = False
            try:
                if spec.capability:
                    adapter = ctx.deps.hub.adapter(spec.capability)
                    execution.adapter, execution.mode = adapter.name, adapter.mode
                else:
                    execution.adapter, execution.mode = "opspilot", DataMode.LOCAL
                async with asyncio.timeout(spec.timeout_seconds):
                    output = await spec.handler(ctx, parsed)
                execution.output = redact(
                    spec.output_model.model_validate(output.model_dump()).model_dump(mode="json")
                )
                execution.status = ExecutionStatus.SUCCEEDED
                execution.error = execution.error_code = None
                return
            except TimeoutError:
                transient, code, message = (
                    True,
                    "timeout",
                    f"No answer within {spec.timeout_seconds:g} seconds",
                )
            except IntegrationError as exc:
                transient, code, message = exc.transient, exc.code, exc.message
            except AppError as exc:
                code, message = exc.code, exc.message
            except Exception as exc:
                log.exception("tool_crashed", tool=spec.name)
                code, message = "internal_error", f"The tool failed unexpectedly ({type(exc).__name__})"
            execution.status, execution.error_code, execution.error = (
                ExecutionStatus.FAILED,
                code,
                redact(message),
            )
            if spec.risk is Risk.SENSITIVE and transient:
                execution.status = ExecutionStatus.UNKNOWN  # the request may have arrived
            if not transient or attempt == spec.retry.attempts:
                return
            await asyncio.sleep(spec.retry.delay_seconds * 2 ** (attempt - 1))

    async def _close(
        self, spec: ToolSpec, execution: ToolExecution, ctx: ToolContext, started: float
    ) -> None:
        execution.finished_at = utcnow()
        execution.duration_ms = int((time.monotonic() - started) * 1000)
        async with self._db.session() as s:
            await s.merge(execution)
            if spec.audited:
                record_audit(
                    s,
                    actor=ctx.principal,
                    action=f"tool.{spec.name}",
                    resource_type="tool",
                    resource_id=spec.name,
                    outcome="success" if execution.status == ExecutionStatus.SUCCEEDED else "failure",
                    workflow_id=ctx.workflow_id,
                    details={
                        "ref": execution.ref,
                        "agent": ctx.agent,
                        "arguments": execution.arguments,
                        "risk": spec.risk,
                        "mode": execution.mode,
                        "adapter": execution.adapter,
                        "duration_ms": execution.duration_ms,
                        "approval_request_id": str(execution.approval_request_id)
                        if execution.approval_request_id
                        else None,
                        "error": execution.error,
                    },
                )

    async def _emit(self, ctx: ToolContext, type_: str, e: ToolExecution) -> None:
        if ctx.workflow_id:
            await self._events.emit(
                ctx.workflow_id,
                type_,
                ctx.agent,
                execution_id=str(e.id),
                ref=e.ref,
                tool=e.tool_name,
                arguments=e.arguments,
                status=e.status,
                mode=e.mode,
                error=e.error,
                duration_ms=e.duration_ms,
            )

    @staticmethod
    def _result(e: ToolExecution) -> ToolResult:
        return ToolResult(
            ok=e.status == ExecutionStatus.SUCCEEDED,
            ref=e.ref,
            tool=e.tool_name,
            output=e.output,
            error_code=e.error_code,
            error=e.error,
            adapter=e.adapter,
            mode=DataMode(e.mode) if e.mode else None,
            execution_id=e.id,
        )


async def sync_tool_definitions(db: Database, registry: ToolRegistry) -> None:
    async with db.session() as s:
        existing = {d.name: d for d in await s.scalars(select(ToolDefinition))}
        for spec in registry.all():
            row = existing.pop(spec.name, None)
            if row is None:
                row = ToolDefinition(name=spec.name)
                s.add(row)
            row.category, row.description, row.permission = spec.category, spec.description, spec.permission
            row.risk, row.timeout_seconds, row.max_attempts = (
                spec.risk,
                spec.timeout_seconds,
                spec.retry.attempts,
            )
            row.input_schema = spec.input_model.model_json_schema()
            row.output_schema = spec.output_model.model_json_schema()
            row.audited, row.is_active = spec.audited, True
        for row in existing.values():
            row.is_active = False
