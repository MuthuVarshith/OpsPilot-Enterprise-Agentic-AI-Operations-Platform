from __future__ import annotations

import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select

from app.api.deps import DbSession, Deps, PageArgs, allow
from app.models import ApprovalRequest, RemediationPlan
from app.models.enums import ApprovalStatus
from app.schemas.api import DecisionBody, RejectBody
from app.security.principal import Principal

router = APIRouter(tags=["approvals"])
Reader = Annotated[Principal, Depends(allow("approvals:read"))]
Decider = Annotated[Principal, Depends(allow("approvals:decide"))]


def approval_out(a: ApprovalRequest, obstacle: str | None) -> dict[str, Any]:
    d = a.decision
    return {
        "id": a.id,
        "workflow_id": a.workflow_id,
        "incident_id": a.workflow.incident_id,
        "incident_reference": a.workflow.incident.reference,
        "incident_title": a.workflow.incident.title,
        "tool_name": a.tool_name,
        "arguments": a.arguments,
        "risk": a.action.risk,
        "rationale": a.action.rationale,
        "requested_by": a.requested_by.full_name,
        "status": a.status,
        "created_at": a.created_at,
        "expires_at": a.expires_at,
        "decided_at": a.decided_at,
        "decided_by": d.decided_by.full_name if d else None,
        "comment": d.comment if d else None,
        "obstacle": obstacle if a.status == ApprovalStatus.PENDING else None,
    }


@router.get("/approvals")
async def list_approvals(
    principal: Reader,
    s: DbSession,
    c: Deps,
    page: PageArgs,
    status: Annotated[list[ApprovalStatus] | None, Query()] = None,
) -> dict[str, Any]:
    query = select(ApprovalRequest)
    if status:
        query = query.where(ApprovalRequest.status.in_(status))
    total = await s.scalar(select(func.count()).select_from(query.subquery()))
    rows = (
        await s.scalars(
            query.order_by(ApprovalRequest.created_at.desc()).limit(page.limit).offset(page.offset)
        )
    ).all()
    plans = {
        p.id: p
        for p in await s.scalars(
            select(RemediationPlan).where(RemediationPlan.id.in_([r.action.plan_id for r in rows]))
        )
    }
    items = []
    for r in rows:
        plan = plans[r.action.plan_id]
        items.append(
            {
                **approval_out(r, c.approvals.obstacle(r, principal)),
                "plan_summary": plan.summary,
                "risk_summary": plan.risk_summary,
                "expected_impact": plan.expected_impact,
                "prerequisites": plan.prerequisites,
            }
        )
    return {"items": items, "total": total, "limit": page.limit, "offset": page.offset}


async def _decide(
    c: Deps, principal: Principal, request_id: uuid.UUID, approve: bool, comment: str | None
) -> dict[str, Any]:
    workflow_id = await c.approvals.decide(principal, request_id, approve=approve, comment=comment)
    c.engine.submit(workflow_id)
    return {"status": "approved" if approve else "rejected", "workflow_id": workflow_id}


@router.post("/approvals/{request_id}/approve")
async def approve(request_id: uuid.UUID, body: DecisionBody, principal: Decider, c: Deps) -> dict[str, Any]:
    return await _decide(c, principal, request_id, True, body.comment)


@router.post("/approvals/{request_id}/reject")
async def reject(request_id: uuid.UUID, body: RejectBody, principal: Decider, c: Deps) -> dict[str, Any]:
    return await _decide(c, principal, request_id, False, body.comment)
