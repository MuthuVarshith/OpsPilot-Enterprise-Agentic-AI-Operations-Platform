from __future__ import annotations

import uuid

from sqlalchemy import select, update

from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError
from app.database.session import Database
from app.models import ApprovalDecision, ApprovalRequest
from app.models.base import utcnow
from app.models.enums import ApprovalStatus
from app.security.principal import Principal
from app.services.audit import record_audit
from app.services.events import EventBus
from app.tools.base import ToolRegistry


class ApprovalService:
    def __init__(
        self, db: Database, events: EventBus, registry: ToolRegistry, *, require_separation: bool
    ) -> None:
        self._db, self._events, self._registry = db, events, registry
        self._separate = require_separation

    def obstacle(self, request: ApprovalRequest, principal: Principal) -> str | None:
        """Why this person cannot decide on this request, or None. The interface shows the same text the API enforces."""
        if not principal.can("approvals:decide"):
            return "Your role does not allow approving actions"
        spec = self._registry.get(request.tool_name)
        if spec is None or not principal.can(spec.permission):
            return f"Your role does not include '{spec.permission if spec else request.tool_name}'"
        if self._separate and request.requested_by_id == principal.user_id:
            return "You started this investigation, so someone else has to decide"
        return None

    async def decide(
        self, principal: Principal, request_id: uuid.UUID, *, approve: bool, comment: str | None
    ) -> uuid.UUID:
        """Returns the workflow that may now continue."""
        principal.require("approvals:decide")
        refusal: Exception | None = None
        async with self._db.session() as s:
            request = await s.scalar(
                select(ApprovalRequest)
                .where(ApprovalRequest.id == request_id)
                .with_for_update(of=ApprovalRequest)
            )
            if request is None:
                raise NotFoundError("This approval request does not exist")
            workflow_id = request.workflow_id
            if request.status != ApprovalStatus.PENDING:
                raise ConflictError(f"This request is already {request.status}")
            details = {"tool": request.tool_name, "arguments": request.arguments, "comment": comment}
            if request.expires_at <= utcnow():
                request.status = ApprovalStatus.EXPIRED
                refusal = ConflictError("This request has expired", code="approval_expired")
            elif reason := self.obstacle(request, principal):
                refusal = PermissionDeniedError(reason)
                record_audit(
                    s,
                    actor=principal,
                    action="approval.decide",
                    resource_type="approval",
                    resource_id=request_id,
                    outcome="denied",
                    workflow_id=workflow_id,
                    details={**details, "reason": reason},
                )
            else:
                request.status = ApprovalStatus.APPROVED if approve else ApprovalStatus.REJECTED
                request.decided_at = utcnow()
                s.add(
                    ApprovalDecision(
                        request_id=request.id,
                        decided_by_id=principal.user_id,
                        approved=approve,
                        comment=comment,
                    )
                )
                if not approve:  # one rejected action stops the whole plan
                    await s.execute(
                        update(ApprovalRequest)
                        .where(
                            ApprovalRequest.workflow_id == workflow_id,
                            ApprovalRequest.id != request.id,
                            ApprovalRequest.status.in_([ApprovalStatus.PENDING, ApprovalStatus.APPROVED]),
                        )
                        .values(status=ApprovalStatus.CANCELLED)
                    )
                record_audit(
                    s,
                    actor=principal,
                    action="approval.approve" if approve else "approval.reject",
                    resource_type="approval",
                    resource_id=request_id,
                    workflow_id=workflow_id,
                    details=details,
                )
        if refusal:  # raised after the commit, so that the denial stays in the audit log
            raise refusal
        await self._events.emit(
            workflow_id,
            "approval.decided",
            approval_id=str(request_id),
            approved=approve,
            by=principal.full_name,
        )
        return workflow_id
