"""Starts, resumes, pauses and cancels workflows, and picks up those that a stopped process left behind."""

from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import Mapping
from datetime import timedelta
from typing import Any

import structlog
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command
from sqlalchemy import exists, or_, select, update
from sqlalchemy.dialects.postgresql import insert

from app.core.config import Settings
from app.core.errors import DependencyUnavailableError
from app.database.session import Database
from app.llm.interfaces.types import LLMUnavailableError
from app.models import ApprovalRequest, Workflow, WorkflowCheckpoint
from app.models.base import utcnow
from app.models.enums import ACTIVE_WORKFLOW, ApprovalStatus, IncidentStatus, TicketKind, WorkflowStatus
from app.models.incidents import Incident
from app.observability.logging import get_logger
from app.observability.tracing import span
from app.orchestration.graph import StepTimeoutError
from app.services.audit import record_audit
from app.services.events import EventBus

log = get_logger(__name__)


class WorkflowTimeoutError(Exception):
    pass


class WorkflowEngine:
    def __init__(
        self,
        settings: Settings,
        db: Database,
        events: EventBus,
        graphs: Mapping[TicketKind, CompiledStateGraph[Any, Any, Any, Any]],
    ) -> None:
        self._settings, self._db, self._events, self._graphs = settings, db, events, graphs
        self.runner_id = uuid.uuid4().hex
        self._slots = asyncio.Semaphore(settings.max_concurrent_workflows)
        self._tasks: dict[uuid.UUID, asyncio.Task[None]] = {}
        self._cancelled: set[uuid.UUID] = set()
        self._housekeeper: asyncio.Task[None] | None = None

    # -- control -----------------------------------------------------------------------------------------------

    def submit(self, workflow_id: uuid.UUID) -> None:
        """Run a workflow, or continue it from its last checkpoint. Safe to call twice: the database lease decides."""
        task = self._tasks.get(workflow_id)
        if task and not task.done():
            # It may be about to stop for an approval that was just given. Look again once it has.
            task.add_done_callback(lambda _: self._start(workflow_id))
            return
        self._start(workflow_id)

    def _start(self, workflow_id: uuid.UUID) -> None:
        current = self._tasks.get(workflow_id)
        if current and not current.done():
            return
        task = asyncio.create_task(self._drive(workflow_id), name=f"workflow-{workflow_id}")
        self._tasks[workflow_id] = task

        def forget(done: asyncio.Task[None]) -> None:
            if self._tasks.get(workflow_id) is done:
                del self._tasks[workflow_id]

        task.add_done_callback(forget)

    async def cancel(self, workflow_id: uuid.UUID) -> None:
        """The flag in the database reaches whichever process runs the workflow, at its next heartbeat at the latest."""
        async with self._db.session() as s:
            await s.execute(update(Workflow).where(Workflow.id == workflow_id).values(cancel_requested=True))
        task = self._tasks.get(workflow_id)
        if task and not task.done():
            self._cancelled.add(workflow_id)
            task.cancel()
            await asyncio.wait([task], timeout=15)
        await self._cancel_idle(workflow_id)

    async def _cancel_idle(self, workflow_id: uuid.UUID) -> None:
        async with self._db.session() as s:
            changed = await s.scalar(
                update(Workflow)
                .where(
                    Workflow.id == workflow_id,
                    Workflow.runner_id.is_(None),
                    Workflow.status.in_(ACTIVE_WORKFLOW),
                )
                .values(
                    status=WorkflowStatus.CANCELLED,
                    status_reason="Cancelled by a person",
                    finished_at=utcnow(),
                )
                .returning(Workflow.incident_id)
            )
            if changed is None:
                return
            await s.execute(
                update(ApprovalRequest)
                .where(
                    ApprovalRequest.workflow_id == workflow_id,
                    ApprovalRequest.status.in_([ApprovalStatus.PENDING, ApprovalStatus.APPROVED]),
                )
                .values(status=ApprovalStatus.CANCELLED)
            )
            await s.execute(update(Incident).where(Incident.id == changed).values(status=IncidentStatus.OPEN))
            record_audit(
                s,
                actor=None,
                action="workflow.cancelled",
                resource_type="workflow",
                resource_id=workflow_id,
                workflow_id=workflow_id,
            )
        await self._events.emit(workflow_id, "workflow.status", status=WorkflowStatus.CANCELLED)

    # -- running -----------------------------------------------------------------------------------------------

    async def _claim(self, workflow_id: uuid.UUID) -> Workflow | None:
        now = utcnow()
        async with self._db.session() as s:
            claimed = await s.scalar(
                update(Workflow)
                .where(
                    Workflow.id == workflow_id,
                    Workflow.status.in_(ACTIVE_WORKFLOW),
                    Workflow.cancel_requested.is_(False),
                    or_(
                        Workflow.runner_id.is_(None),
                        Workflow.heartbeat_at < now - timedelta(seconds=self._settings.lease_seconds),
                    ),
                )
                .values(
                    runner_id=self.runner_id,
                    heartbeat_at=now,
                    status=WorkflowStatus.RUNNING,
                    status_reason=None,
                )
                .returning(Workflow.id)
            )
            if claimed is None:
                return None
            workflow = await s.get_one(Workflow, workflow_id, populate_existing=True)
            workflow.started_at = workflow.started_at or now
            return workflow

    async def _heartbeat(self, workflow_id: uuid.UUID, driver: asyncio.Task[Any]) -> None:
        while True:
            await asyncio.sleep(self._settings.lease_seconds / 4)
            async with self._db.session() as s:
                cancel = await s.scalar(
                    update(Workflow)
                    .where(Workflow.id == workflow_id, Workflow.runner_id == self.runner_id)
                    .values(heartbeat_at=utcnow())
                    .returning(Workflow.cancel_requested)
                )
            if cancel is None or cancel:  # someone else took over, or a person cancelled
                if cancel:
                    self._cancelled.add(workflow_id)
                driver.cancel()
                return

    async def _drive(self, workflow_id: uuid.UUID) -> None:
        async with self._slots:
            workflow = await self._claim(workflow_id)
            if workflow is None:
                return
            started = time.monotonic()
            driver = asyncio.current_task()
            assert driver is not None
            heartbeat = asyncio.create_task(self._heartbeat(workflow_id, driver))
            status: WorkflowStatus | None = WorkflowStatus.FAILED
            reason: str | None = None
            with structlog.contextvars.bound_contextvars(workflow_id=str(workflow_id)):
                try:
                    await self._events.emit(workflow_id, "workflow.status", status=WorkflowStatus.RUNNING)
                    with span("workflow.run", workflow_id=workflow_id):
                        status = await self._advance(workflow, workflow.active_seconds)
                except LLMUnavailableError as exc:
                    status, reason = WorkflowStatus.PAUSED, str(exc)
                except (StepTimeoutError, DependencyUnavailableError) as exc:
                    status, reason = WorkflowStatus.PAUSED, str(exc)
                except WorkflowTimeoutError as exc:
                    reason = str(exc)
                except asyncio.CancelledError:
                    if workflow_id in self._cancelled:
                        status = WorkflowStatus.PAUSED  # `_cancel_idle` makes it final below
                    else:
                        status = (
                            None  # the process is stopping: leave it as running, so another one takes over
                        )
                        raise
                except Exception as exc:
                    log.exception("workflow_failed")
                    reason = f"{type(exc).__name__}: {exc}"[:1000]
                finally:
                    heartbeat.cancel()
                    await asyncio.shield(
                        self._release(workflow_id, status, reason, time.monotonic() - started)
                    )
        if workflow_id in self._cancelled:
            self._cancelled.discard(workflow_id)
            await self._cancel_idle(workflow_id)

    async def _advance(self, workflow: Workflow, used: float) -> WorkflowStatus:
        workflow_id, graph = workflow.id, self._graphs[TicketKind(workflow.incident.kind)]
        config: Any = {"configurable": {"thread_id": str(workflow_id)}, "recursion_limit": 60}
        snapshot = await graph.aget_state(config)
        if not snapshot.values:
            entry: Any = {"workflow_id": str(workflow_id)}
        elif snapshot.interrupts:
            entry = Command(resume=True)
        elif snapshot.next:
            entry = None  # continue with the steps that had not finished
        else:
            return WorkflowStatus.COMPLETED
        left = self._settings.workflow_timeout_seconds - used
        if left <= 0:
            raise WorkflowTimeoutError(
                f"The workflow used up its {self._settings.workflow_timeout_seconds:g} seconds of working time"
            )
        try:
            async with asyncio.timeout(left) as limit:
                async for checkpoint in graph.astream(
                    entry, config, stream_mode="checkpoints", durability="sync"
                ):
                    await self._index_checkpoint(workflow_id, checkpoint)
        except TimeoutError as exc:
            if limit.expired():
                raise WorkflowTimeoutError(
                    f"The workflow used up its {self._settings.workflow_timeout_seconds:g} seconds of working time"
                ) from exc
            raise
        snapshot = await graph.aget_state(config)
        return WorkflowStatus.WAITING_APPROVAL if snapshot.interrupts else WorkflowStatus.COMPLETED

    async def _index_checkpoint(self, workflow_id: uuid.UUID, checkpoint: Any) -> None:
        async with self._db.session() as s:
            await s.execute(
                insert(WorkflowCheckpoint)
                .values(
                    id=uuid.uuid4(),
                    workflow_id=workflow_id,
                    step=checkpoint["metadata"].get("step", 0),
                    next_nodes=list(checkpoint["next"]),
                    checkpoint_id=checkpoint["config"]["configurable"]["checkpoint_id"],
                )
                .on_conflict_do_nothing()
            )

    async def _release(
        self, workflow_id: uuid.UUID, status: WorkflowStatus | None, reason: str | None, seconds: float
    ) -> None:
        values: dict[str, Any] = {"runner_id": None, "active_seconds": Workflow.active_seconds + seconds}
        if status:
            values |= {"status": status, "status_reason": reason}
            if status in (WorkflowStatus.COMPLETED, WorkflowStatus.FAILED):
                values["finished_at"] = utcnow()
        async with self._db.session() as s:
            released = await s.scalar(
                update(Workflow)
                .where(Workflow.id == workflow_id, Workflow.runner_id == self.runner_id)
                .values(**values)
                .returning(Workflow.incident_id)
            )
            if released and status is WorkflowStatus.FAILED:
                await s.execute(
                    update(Incident).where(Incident.id == released).values(status=IncidentStatus.ESCALATED)
                )
        if released and status and workflow_id not in self._cancelled:
            log.info("workflow_status", status=status, reason=reason)
            await self._events.emit(workflow_id, "workflow.status", status=status, reason=reason)

    # -- housekeeping ------------------------------------------------------------------------------------------

    async def start(self) -> None:
        await self.sweep()
        self._housekeeper = asyncio.create_task(self._housekeeping())

    async def _housekeeping(self) -> None:
        while True:
            await asyncio.sleep(10)
            try:
                await self.sweep()
            except Exception:
                log.exception("housekeeping_failed")

    async def sweep(self) -> None:
        """Expire old approval requests, and continue every workflow that could go on but that nobody is running."""
        now = utcnow()
        async with self._db.session() as s:
            expired = (
                await s.execute(
                    update(ApprovalRequest)
                    .where(
                        ApprovalRequest.status == ApprovalStatus.PENDING, ApprovalRequest.expires_at <= now
                    )
                    .values(status=ApprovalStatus.EXPIRED)
                    .returning(ApprovalRequest.id, ApprovalRequest.workflow_id)
                )
            ).all()
            for approval_id, workflow_id in expired:
                record_audit(
                    s,
                    actor=None,
                    action="approval.expired",
                    resource_type="approval",
                    resource_id=approval_id,
                    workflow_id=workflow_id,
                )
            undecided = exists().where(
                ApprovalRequest.workflow_id == Workflow.id, ApprovalRequest.status == ApprovalStatus.PENDING
            )
            ready = (
                await s.scalars(
                    select(Workflow.id).where(
                        or_(
                            (Workflow.status == WorkflowStatus.QUEUED) & Workflow.runner_id.is_(None),
                            (Workflow.status == WorkflowStatus.WAITING_APPROVAL)
                            & Workflow.runner_id.is_(None)
                            & ~undecided,
                            (Workflow.status == WorkflowStatus.RUNNING)
                            & or_(
                                Workflow.runner_id.is_(None),
                                Workflow.heartbeat_at < now - timedelta(seconds=self._settings.lease_seconds),
                            ),
                        )
                    )
                )
            ).all()
            stuck = (
                await s.scalars(
                    select(Workflow.id).where(
                        Workflow.cancel_requested,
                        Workflow.status.in_(ACTIVE_WORKFLOW),
                        or_(
                            Workflow.runner_id.is_(None),
                            Workflow.heartbeat_at < now - timedelta(seconds=self._settings.lease_seconds),
                        ),
                    )
                )
            ).all()
            if stuck:
                await s.execute(update(Workflow).where(Workflow.id.in_(stuck)).values(runner_id=None))
        for workflow_id in stuck:
            await self._cancel_idle(workflow_id)
        for workflow_id in ready:
            if workflow_id not in self._tasks and workflow_id not in stuck:
                self._start(workflow_id)

    async def stop(self) -> None:
        if self._housekeeper:
            self._housekeeper.cancel()
        tasks = list(self._tasks.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def wait_idle(self, workflow_id: uuid.UUID) -> None:
        """Wait until this process has nothing left to do for a workflow. Used by tests."""
        while (task := self._tasks.get(workflow_id)) is not None:
            await asyncio.wait([task])
            await asyncio.sleep(0)
