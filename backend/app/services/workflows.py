from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.core.errors import ConflictError, NotFoundError
from app.database.session import Database
from app.llm.router import LLMRouter
from app.models import Workflow
from app.models.enums import IncidentStatus, TicketKind, WorkflowStatus
from app.orchestration.engine import WorkflowEngine
from app.security.principal import Principal
from app.services import incidents
from app.services.audit import record_audit


class WorkflowService:
    def __init__(self, db: Database, engine: WorkflowEngine, llm: LLMRouter) -> None:
        self._db, self._engine, self._llm = db, engine, llm

    async def investigate(self, principal: Principal, incident_id: uuid.UUID) -> uuid.UUID:
        principal.require("workflows:run")
        try:
            async with self._db.session() as s:
                incident = await incidents.get(s, incident_id)
                if incident.kind == TicketKind.BUG:
                    principal.require("code:run")
                if incident.status == IncidentStatus.CLOSED:
                    raise ConflictError("This incident is closed")
                info = self._llm.primary.get_model_info()
                workflow = Workflow(
                    incident_id=incident_id,
                    requested_by_id=principal.user_id,
                    llm_provider=info.provider,
                    llm_model=info.model,
                )
                s.add(workflow)
                await s.flush()
                record_audit(
                    s,
                    actor=principal,
                    action="workflow.start",
                    resource_type="workflow",
                    resource_id=workflow.id,
                    workflow_id=workflow.id,
                    details={"incident": incident.reference, "provider": info.provider},
                )
        except IntegrityError as exc:
            raise ConflictError(
                "This incident is already being investigated", code="already_running"
            ) from exc
        self._engine.submit(workflow.id)
        return workflow.id

    async def resume(self, principal: Principal, workflow_id: uuid.UUID) -> None:
        principal.require("workflows:run")
        try:
            async with self._db.session() as s:
                workflow = await self._get(s, workflow_id, lock=True)
                if workflow.status not in (WorkflowStatus.PAUSED, WorkflowStatus.FAILED):
                    raise ConflictError(
                        f"This investigation is {workflow.status.replace('_', ' ')}, so there is nothing to resume"
                    )
                workflow.status, workflow.status_reason, workflow.finished_at = (
                    WorkflowStatus.QUEUED,
                    None,
                    None,
                )
                record_audit(
                    s,
                    actor=principal,
                    action="workflow.resume",
                    resource_type="workflow",
                    resource_id=workflow_id,
                    workflow_id=workflow_id,
                )
        except IntegrityError as exc:
            raise ConflictError(
                "Another investigation of this incident is active", code="already_running"
            ) from exc
        self._engine.submit(workflow_id)

    async def cancel(self, principal: Principal, workflow_id: uuid.UUID) -> None:
        principal.require("workflows:run")
        async with self._db.session() as s:
            workflow = await self._get(s, workflow_id)
            if workflow.status in (WorkflowStatus.COMPLETED, WorkflowStatus.FAILED, WorkflowStatus.CANCELLED):
                raise ConflictError(f"This investigation is already {workflow.status}")
            record_audit(
                s,
                actor=principal,
                action="workflow.cancel",
                resource_type="workflow",
                resource_id=workflow_id,
                workflow_id=workflow_id,
            )
        await self._engine.cancel(workflow_id)

    @staticmethod
    async def _get(s, workflow_id: uuid.UUID, *, lock: bool = False) -> Workflow:  # type: ignore[no-untyped-def]
        query = select(Workflow).where(Workflow.id == workflow_id)
        workflow = await s.scalar(query.with_for_update(of=Workflow) if lock else query)
        if workflow is None:
            raise NotFoundError("This investigation does not exist")
        return workflow
