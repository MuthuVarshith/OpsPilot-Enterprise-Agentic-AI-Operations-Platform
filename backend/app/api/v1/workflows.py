from __future__ import annotations

import asyncio
import uuid
from contextlib import suppress
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, WebSocket, WebSocketDisconnect
from fastapi.responses import PlainTextResponse
from sqlalchemy import func, select

from app.agents.agents import AGENTS
from app.api.deps import DbSession, Deps, PageArgs, allow, load_principal
from app.api.v1.approvals import approval_out
from app.container import Container
from app.core.errors import AppError, NotFoundError
from app.models import (
    AgentExecution,
    ApprovalRequest,
    InvestigationEvidence,
    LLMCall,
    RemediationPlan,
    RootCauseHypothesis,
    ToolExecution,
    Workflow,
    WorkflowCheckpoint,
)
from app.models.workflow import hypothesis_evidence
from app.security.principal import Principal

router = APIRouter(tags=["workflows"])
Reader = Annotated[Principal, Depends(allow("incidents:read"))]
Runner = Annotated[Principal, Depends(allow("workflows:run"))]


def _summary(w: Workflow) -> dict[str, Any]:
    return {
        "id": w.id,
        "incident_id": w.incident_id,
        "kind": w.incident.kind,
        "incident_reference": w.incident.reference,
        "incident_title": w.incident.title,
        "status": w.status,
        "status_reason": w.status_reason,
        "current_node": w.current_node,
        "outcome": w.outcome,
        "llm_provider": w.llm_provider,
        "llm_model": w.llm_model,
        "requested_by": w.requested_by.full_name,
        "created_at": w.created_at,
        "started_at": w.started_at,
        "finished_at": w.finished_at,
        "active_seconds": round(w.active_seconds, 1),
    }


async def _get(s: DbSession, workflow_id: uuid.UUID) -> Workflow:
    workflow = await s.get(Workflow, workflow_id)
    if workflow is None:
        raise NotFoundError("This investigation does not exist")
    return workflow


@router.get("/workflows")
async def list_workflows(
    _: Reader, s: DbSession, page: PageArgs, incident_id: uuid.UUID | None = None, status: str | None = None
) -> dict[str, Any]:
    query = select(Workflow)
    if incident_id:
        query = query.where(Workflow.incident_id == incident_id)
    if status:
        query = query.where(Workflow.status == status)
    total = await s.scalar(select(func.count()).select_from(query.subquery()))
    rows = await s.scalars(query.order_by(Workflow.created_at.desc()).limit(page.limit).offset(page.offset))
    return {"items": [_summary(w) for w in rows], "total": total, "limit": page.limit, "offset": page.offset}


@router.get("/workflows/{workflow_id}")
async def get_workflow(workflow_id: uuid.UUID, principal: Reader, s: DbSession, c: Deps) -> dict[str, Any]:
    """Everything the investigation workspace shows, read from saved records."""
    w = await _get(s, workflow_id)

    async def rows(model: Any, order: Any) -> Any:
        return (await s.scalars(select(model).where(model.workflow_id == workflow_id).order_by(order))).all()

    agents = await rows(AgentExecution, AgentExecution.started_at)
    tools = await rows(ToolExecution, ToolExecution.started_at)
    evidence = await rows(InvestigationEvidence, InvestigationEvidence.created_at)
    hypotheses = await rows(RootCauseHypothesis, RootCauseHypothesis.round.desc())
    plans = await rows(RemediationPlan, RemediationPlan.attempt.desc())
    approvals = await rows(ApprovalRequest, ApprovalRequest.created_at)
    links: dict[uuid.UUID, dict[str, list[str]]] = {}
    if hypotheses:
        for hypothesis_id, relation, ref in await s.execute(
            select(
                hypothesis_evidence.c.hypothesis_id, hypothesis_evidence.c.relation, InvestigationEvidence.ref
            )
            .join(InvestigationEvidence, InvestigationEvidence.id == hypothesis_evidence.c.evidence_id)
            .where(hypothesis_evidence.c.hypothesis_id.in_([h.id for h in hypotheses]))
        ):
            links.setdefault(hypothesis_id, {"supports": [], "contradicts": []})[relation].append(ref)
    calls = (
        await s.execute(
            select(
                LLMCall.provider,
                LLMCall.model,
                LLMCall.mocked,
                LLMCall.is_fallback,
                func.count(),
                func.sum(LLMCall.input_tokens),
                func.sum(LLMCall.output_tokens),
                func.avg(LLMCall.latency_ms),
                func.sum(LLMCall.retries),
            )
            .where(LLMCall.workflow_id == workflow_id)
            .group_by(LLMCall.provider, LLMCall.model, LLMCall.mocked, LLMCall.is_fallback)
        )
    ).all()
    refs = {t.id: t.ref for t in tools}
    number = lambda ref: int(ref[1:])
    return {
        **_summary(w),
        "triage": w.triage,
        "verification": w.verification,
        "bug": w.incident.bug,
        "bug_result": w.bug_result,
        "has_report": w.report_markdown is not None,
        "agents": [
            {
                "id": a.id,
                "agent": a.agent,
                "title": AGENTS[a.agent].title if a.agent in AGENTS else a.agent,
                "round": a.round,
                "status": a.status,
                "summary": a.summary,
                "error": a.error,
                "mocked": a.mocked,
                "started_at": a.started_at,
                "finished_at": a.finished_at,
                "duration_ms": a.duration_ms,
            }
            for a in agents
        ],
        "tools": [
            {
                "id": t.id,
                "ref": t.ref,
                "tool": t.tool_name,
                "agent_execution_id": t.agent_execution_id,
                "arguments": t.arguments,
                "status": t.status,
                "mode": t.mode,
                "adapter": t.adapter,
                "output": t.output,
                "error": t.error,
                "error_code": t.error_code,
                "attempts": t.attempts,
                "started_at": t.started_at,
                "duration_ms": t.duration_ms,
                "approval_request_id": t.approval_request_id,
            }
            for t in tools
        ],
        "evidence": sorted(
            (
                {
                    "ref": e.ref,
                    "kind": e.kind,
                    "source_type": e.source_type,
                    "statement": e.statement,
                    "excerpt": e.excerpt,
                    "tool_ref": refs.get(e.tool_execution_id),
                    "chunk_id": e.chunk_id,
                }
                for e in evidence
            ),
            key=lambda e: number(e["ref"]),
        ),
        "hypotheses": [
            {
                "id": h.id,
                "round": h.round,
                "rank": h.rank,
                "title": h.title,
                "explanation": h.explanation,
                "confidence": h.confidence,
                "model_confidence": h.model_confidence,
                "confidence_reason": h.confidence_reason,
                "status": h.status,
                **{
                    k: sorted(v, key=number)
                    for k, v in links.get(h.id, {"supports": [], "contradicts": []}).items()
                },
            }
            for h in sorted(hypotheses, key=lambda h: (-h.round, h.rank))
        ],
        "plans": [
            {
                "id": p.id,
                "attempt": p.attempt,
                "hypothesis_id": p.hypothesis_id,
                "summary": p.summary,
                "risk_summary": p.risk_summary,
                "expected_impact": p.expected_impact,
                "prerequisites": p.prerequisites,
                "manual_steps": p.manual_steps,
                "status": p.status,
                "actions": [
                    {
                        "id": a.id,
                        "tool_name": a.tool_name,
                        "arguments": a.arguments,
                        "risk": a.risk,
                        "rationale": a.rationale,
                    }
                    for a in p.actions
                ],
            }
            for p in plans
        ],
        "approvals": [approval_out(a, c.approvals.obstacle(a, principal)) for a in approvals],
        "llm": [
            {
                "provider": p,
                "model": m,
                "mocked": mock,
                "is_fallback": fb,
                "calls": n,
                "input_tokens": i,
                "output_tokens": o,
                "average_ms": round(float(avg)),
                "retries": int(r),
            }
            for p, m, mock, fb, n, i, o, avg, r in calls
        ],
    }


@router.get("/workflows/{workflow_id}/events")
async def list_events(
    workflow_id: uuid.UUID,
    _: Reader,
    s: DbSession,
    c: Deps,
    after: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=1000)] = 500,
) -> dict[str, Any]:
    await _get(s, workflow_id)
    return {"items": await c.events.history(workflow_id, after, limit)}


@router.get("/workflows/{workflow_id}/checkpoints")
async def list_checkpoints(workflow_id: uuid.UUID, _: Reader, s: DbSession) -> dict[str, Any]:
    await _get(s, workflow_id)
    rows = await s.scalars(
        select(WorkflowCheckpoint)
        .where(WorkflowCheckpoint.workflow_id == workflow_id)
        .order_by(WorkflowCheckpoint.created_at)
    )
    return {
        "items": [
            {
                "checkpoint_id": r.checkpoint_id,
                "step": r.step,
                "next_nodes": r.next_nodes,
                "created_at": r.created_at,
            }
            for r in rows
        ]
    }


@router.get("/workflows/{workflow_id}/report", response_class=PlainTextResponse)
async def get_report(workflow_id: uuid.UUID, _: Reader, s: DbSession) -> PlainTextResponse:
    workflow = await _get(s, workflow_id)
    if workflow.report_markdown is None:
        raise NotFoundError("The report is written when the investigation ends")
    return PlainTextResponse(workflow.report_markdown, media_type="text/markdown")


@router.post("/workflows/{workflow_id}/cancel", status_code=202)
async def cancel(workflow_id: uuid.UUID, principal: Runner, c: Deps) -> dict[str, str]:
    await c.workflows.cancel(principal, workflow_id)
    return {"status": "cancelling"}


@router.post("/workflows/{workflow_id}/resume", status_code=202)
async def resume(workflow_id: uuid.UUID, principal: Runner, c: Deps) -> dict[str, str]:
    await c.workflows.resume(principal, workflow_id)
    return {"status": "queued"}


@router.websocket("/workflows/{workflow_id}/stream")
async def stream(websocket: WebSocket, workflow_id: uuid.UUID) -> None:
    """Live events. The first message must be {"token": "...", "after": 0}, which keeps the token out of URLs and logs."""
    c: Container = websocket.app.state.container
    origin = websocket.headers.get("origin")
    if (
        origin
        and origin not in c.settings.cors_origins.split(",")
        and origin.split("://")[-1] != websocket.headers.get("host")
    ):
        await websocket.close(code=4403)
        return
    await websocket.accept()
    try:
        hello = await asyncio.wait_for(websocket.receive_json(), timeout=10)
        principal = await load_principal(c, str(hello["token"]))
        principal.require("incidents:read")
        after = int(hello.get("after", 0))
    except (AppError, KeyError, TypeError, ValueError, TimeoutError):
        await websocket.close(code=4401)
        return
    except WebSocketDisconnect:
        return

    async def send() -> None:
        async for event in c.events.stream(workflow_id, after):
            await websocket.send_json(event or {"type": "ping"})

    async def watch() -> None:  # notices when the browser goes away
        while True:
            await websocket.receive_text()

    tasks = [asyncio.create_task(send()), asyncio.create_task(watch())]
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        with suppress(RuntimeError, WebSocketDisconnect):
            await websocket.close()
