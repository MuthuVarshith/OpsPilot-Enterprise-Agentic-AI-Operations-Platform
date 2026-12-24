from __future__ import annotations

import asyncio
import time
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

import structlog
from pydantic import BaseModel
from sqlalchemy import update

from app.agents.agents import AGENTS
from app.agents.base import AgentRun, Toolbox
from app.core.config import Settings
from app.core.redaction import redact
from app.database.session import Database
from app.llm.router import CallScope, LLMRouter, call_scope
from app.models import AgentExecution
from app.models.base import utcnow
from app.models.enums import ExecutionStatus
from app.observability.tracing import span
from app.security.principal import Principal
from app.services.events import EventBus
from app.tools.base import ToolContext, ToolDeps
from app.tools.executor import ToolExecutor


class AgentRunner:
    """Runs one agent, and records when it ran, what it returned and whether a mock was behind it."""

    def __init__(
        self,
        settings: Settings,
        db: Database,
        llm: LLMRouter,
        executor: ToolExecutor,
        events: EventBus,
        deps: ToolDeps,
    ) -> None:
        self._settings, self._db, self._llm, self._executor = settings, db, llm, executor
        self._events, self._deps = events, deps

    async def run[T](
        self,
        agent_name: str,
        workflow_id: uuid.UUID,
        principal: Principal,
        round_: int,
        work: Callable[[AgentRun], Awaitable[T]],
        summarise: Callable[[T], str],
    ) -> tuple[T, Toolbox]:
        agent = AGENTS[agent_name]
        async with self._db.session() as s:
            execution = AgentExecution(workflow_id=workflow_id, agent=agent_name, round=round_)
            s.add(execution)
        scope = CallScope(workflow_id, execution.id)
        token = call_scope.set(scope)
        context = ToolContext(self._deps, principal, workflow_id, execution.id, agent_name)
        toolbox = Toolbox(self._executor, context, agent.allowed_tools)
        started = time.monotonic()

        async def note(text: str) -> None:
            await self._events.emit(workflow_id, "agent.note", agent_name, text=text)

        await self._events.emit(workflow_id, "agent.started", agent_name, title=agent.title, round=round_)
        status, error, summary, output = ExecutionStatus.SUCCEEDED, None, None, None
        try:
            with (
                structlog.contextvars.bound_contextvars(
                    agent=agent_name, agent_execution_id=str(execution.id)
                ),
                span("agent.run", agent=agent_name, workflow_id=workflow_id, round=round_),
            ):
                result = await work(AgentRun(self._llm, toolbox, self._settings.agent_max_steps, note))
            summary = summarise(result)
            output = _plain(result)
            return result, toolbox
        except asyncio.CancelledError:
            status = ExecutionStatus.CANCELLED
            raise
        except Exception as exc:
            status, error = ExecutionStatus.FAILED, f"{type(exc).__name__}: {exc}"[:2000]
            raise
        finally:
            call_scope.reset(token)
            duration = int((time.monotonic() - started) * 1000)
            await asyncio.shield(
                self._finish(
                    execution.id,
                    workflow_id,
                    agent_name,
                    status,
                    summary,
                    output,
                    error,
                    scope.mocked,
                    duration,
                )
            )

    async def _finish(
        self,
        execution_id: uuid.UUID,
        workflow_id: uuid.UUID,
        agent: str,
        status: ExecutionStatus,
        summary: str | None,
        output: dict[str, Any] | None,
        error: str | None,
        mocked: bool,
        duration: int,
    ) -> None:
        async with self._db.session() as s:
            await s.execute(
                update(AgentExecution)
                .where(AgentExecution.id == execution_id)
                .values(
                    status=status,
                    summary=redact(summary),
                    output=redact(output),
                    error=redact(error),
                    mocked=mocked,
                    finished_at=utcnow(),
                    duration_ms=duration,
                )
            )
        await self._events.emit(
            workflow_id,
            "agent.finished",
            agent,
            status=status,
            summary=summary,
            error=error,
            mocked=mocked,
            duration_ms=duration,
        )


def _plain(result: Any) -> dict[str, Any] | None:
    return result.model_dump(mode="json") if isinstance(result, BaseModel) else None
