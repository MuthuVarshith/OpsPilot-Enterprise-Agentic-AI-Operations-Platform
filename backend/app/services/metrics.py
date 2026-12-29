"""Operational figures, computed from saved executions. Nothing is estimated: a figure without data is null."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from sqlalchemy import case, func, select

from app.database.session import Database
from app.models import AgentExecution, ApprovalRequest, Incident, LLMCall, ToolExecution, Workflow
from app.models.base import utcnow
from app.models.enums import ApprovalStatus, ExecutionStatus, TicketKind


def _num(value: Any, digits: int = 1) -> float | None:
    return None if value is None else round(float(value), digits)


async def overview(db: Database, days: int) -> dict[str, Any]:
    since = utcnow() - timedelta(days=days)
    only_incidents = Incident.kind == TicketKind.INCIDENT
    of_incidents = Workflow.incident.has(only_incidents)
    seconds = lambda a, b: func.extract("epoch", a - b)
    async with db.session() as s:
        incidents = dict(
            (
                await s.execute(
                    select(Incident.status, func.count()).where(only_incidents).group_by(Incident.status)
                )
            )
            .tuples()
            .all()
        )
        severity = dict(
            (
                await s.execute(
                    select(func.coalesce(Incident.severity, "unknown"), func.count())
                    .where(only_incidents, Incident.status.not_in(["resolved", "closed"]))
                    .group_by(Incident.severity)
                )
            )
            .tuples()
            .all()
        )
        day = func.date_trunc("day", Incident.created_at)
        daily = (
            await s.execute(
                select(day, func.count(), func.count(Incident.resolved_at))
                .where(only_incidents, Incident.created_at >= since)
                .group_by(day)
                .order_by(day)
            )
        ).all()
        resolution = (
            await s.execute(
                select(
                    func.count(),
                    func.avg(seconds(Incident.resolved_at, Incident.created_at)),
                    func.percentile_cont(0.5).within_group(
                        seconds(Incident.resolved_at, Incident.created_at)
                    ),
                ).where(only_incidents, Incident.resolved_at.is_not(None), Incident.created_at >= since)
            )
        ).one()
        workflows = dict(
            (
                await s.execute(
                    select(Workflow.status, func.count())
                    .where(of_incidents, Workflow.created_at >= since)
                    .group_by(Workflow.status)
                )
            )
            .tuples()
            .all()
        )
        outcomes = dict(
            (
                await s.execute(
                    select(Workflow.outcome, func.count())
                    .where(of_incidents, Workflow.created_at >= since, Workflow.outcome.is_not(None))
                    .group_by(Workflow.outcome)
                )
            )
            .tuples()
            .all()
        )
        agents = (
            await s.execute(
                select(
                    AgentExecution.agent,
                    func.count(),
                    func.avg(AgentExecution.duration_ms),
                    func.max(AgentExecution.duration_ms),
                    func.sum(case((AgentExecution.status == ExecutionStatus.FAILED, 1), else_=0)),
                )
                .where(AgentExecution.started_at >= since)
                .group_by(AgentExecution.agent)
                .order_by(AgentExecution.agent)
            )
        ).all()
        tools = (
            await s.execute(
                select(
                    ToolExecution.tool_name,
                    func.count(),
                    func.avg(ToolExecution.duration_ms),
                    func.sum(
                        case(
                            (ToolExecution.status.in_([ExecutionStatus.FAILED, ExecutionStatus.UNKNOWN]), 1),
                            else_=0,
                        )
                    ),
                    func.sum(case((ToolExecution.status == ExecutionStatus.DENIED, 1), else_=0)),
                    func.sum(func.greatest(ToolExecution.attempts - 1, 0)),
                )
                .where(ToolExecution.started_at >= since)
                .group_by(ToolExecution.tool_name)
                .order_by(func.count().desc())
            )
        ).all()
        llm = (
            await s.execute(
                select(
                    LLMCall.provider,
                    LLMCall.model,
                    LLMCall.mocked,
                    func.count(),
                    func.avg(LLMCall.latency_ms),
                    func.sum(LLMCall.input_tokens),
                    func.sum(LLMCall.output_tokens),
                    func.sum(LLMCall.retries),
                    func.sum(case((LLMCall.ok, 0), else_=1)),
                    func.sum(case((LLMCall.is_fallback, 1), else_=0)),
                )
                .where(LLMCall.created_at >= since)
                .group_by(LLMCall.provider, LLMCall.model, LLMCall.mocked)
            )
        ).all()
        approvals = (
            await s.execute(
                select(
                    func.sum(case((ApprovalRequest.status == ApprovalStatus.PENDING, 1), else_=0)),
                    func.avg(seconds(ApprovalRequest.decided_at, ApprovalRequest.created_at)),
                ).where(ApprovalRequest.created_at >= since)
            )
        ).one()
    runs, failures = sum(t[1] for t in tools), sum(t[3] for t in tools)
    return {
        "days": days,
        "incidents": {
            "by_status": incidents,
            "open_by_severity": severity,
            "daily": [{"day": d.date().isoformat(), "opened": n, "resolved": r} for d, n, r in daily],
        },
        "resolution": {
            "count": resolution[0],
            "average_seconds": _num(resolution[1]),
            "median_seconds": _num(resolution[2]),
        },
        "workflows": {"by_status": workflows, "by_outcome": outcomes},
        "approvals": {"pending": int(approvals[0] or 0), "average_wait_seconds": _num(approvals[1])},
        "agents": [
            {"agent": a, "runs": n, "average_ms": _num(avg, 0), "max_ms": mx, "failed": int(f)}
            for a, n, avg, mx, f in agents
        ],
        "tools": {
            "calls": runs,
            "failure_rate": _num(failures / runs, 4) if runs else None,
            "items": [
                {
                    "tool": t,
                    "calls": n,
                    "average_ms": _num(avg, 0),
                    "failed": int(f),
                    "denied": int(d),
                    "retries": int(r or 0),
                }
                for t, n, avg, f, d, r in tools
            ],
        },
        "llm": [
            {
                "provider": p,
                "model": m,
                "mocked": mock,
                "calls": n,
                "average_ms": _num(avg, 0),
                "input_tokens": i,
                "output_tokens": o,
                "retries": int(r or 0),
                "failed": int(f),
                "fallback_calls": int(fb),
            }
            for p, m, mock, n, avg, i, o, r, f, fb in llm
        ],
    }
