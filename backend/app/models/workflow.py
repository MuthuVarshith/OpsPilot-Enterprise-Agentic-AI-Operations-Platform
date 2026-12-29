from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Column,
    ForeignKey,
    Identity,
    Index,
    String,
    Table,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base, CreatedAt, Timestamps, UUIDPrimaryKey, one_of, utcnow
from app.models.enums import (
    ApprovalStatus,
    DataMode,
    EvidenceKind,
    ExecutionStatus,
    HypothesisStatus,
    PlanStatus,
    Risk,
    WorkflowStatus,
)
from app.models.identity import User
from app.models.incidents import Incident


class Workflow(UUIDPrimaryKey, Timestamps, Base):
    __tablename__ = "workflows"
    incident_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("incidents.id", ondelete="CASCADE"), index=True)
    requested_by_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), index=True
    )
    status: Mapped[str] = mapped_column(String(30), default=WorkflowStatus.QUEUED, index=True)
    status_reason: Mapped[str | None] = mapped_column(Text)
    current_node: Mapped[str | None] = mapped_column(String(60))
    llm_provider: Mapped[str] = mapped_column(String(40))
    llm_model: Mapped[str] = mapped_column(String(120))
    outcome: Mapped[str | None] = mapped_column(String(40))
    triage: Mapped[dict[str, Any] | None]
    verification: Mapped[dict[str, Any] | None]
    bug_result: Mapped[dict[str, Any] | None]  # what the sandbox showed, for bug tickets
    report_markdown: Mapped[str | None] = mapped_column(Text)
    runner_id: Mapped[str | None] = mapped_column(String(60))
    heartbeat_at: Mapped[datetime | None]
    cancel_requested: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    started_at: Mapped[datetime | None]
    finished_at: Mapped[datetime | None]
    active_seconds: Mapped[float] = mapped_column(default=0.0, server_default=text("0"))
    incident: Mapped[Incident] = relationship(lazy="joined")
    requested_by: Mapped[User] = relationship(lazy="joined")

    __table_args__ = (
        one_of("status", WorkflowStatus),
        # One live investigation per incident, enforced by the database and not only by the service.
        Index(
            "uq_workflows_one_active_per_incident",
            "incident_id",
            unique=True,
            postgresql_where=text("status IN ('queued', 'running', 'waiting_approval', 'paused')"),
        ),
    )


class WorkflowCheckpoint(UUIDPrimaryKey, CreatedAt, Base):
    """An index over LangGraph's saved checkpoints, so the API can list them without reading its internal tables."""

    __tablename__ = "workflow_checkpoints"
    workflow_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workflows.id", ondelete="CASCADE"))
    checkpoint_id: Mapped[str] = mapped_column(String(100))
    step: Mapped[int]
    next_nodes: Mapped[list[str]]

    __table_args__ = (UniqueConstraint("workflow_id", "checkpoint_id"),)


class WorkflowEvent(CreatedAt, Base):
    __tablename__ = "workflow_events"
    seq: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    workflow_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workflows.id", ondelete="CASCADE"))
    type: Mapped[str] = mapped_column(String(60))
    agent: Mapped[str | None] = mapped_column(String(60))
    payload: Mapped[dict[str, Any]] = mapped_column(default=dict)

    __table_args__ = (Index("ix_workflow_events_workflow_id_seq", "workflow_id", "seq"),)


class AgentExecution(UUIDPrimaryKey, Base):
    __tablename__ = "agent_executions"
    workflow_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workflows.id", ondelete="CASCADE"), index=True)
    agent: Mapped[str] = mapped_column(String(60), index=True)
    round: Mapped[int] = mapped_column(default=1)
    status: Mapped[str] = mapped_column(String(20), default=ExecutionStatus.RUNNING)
    summary: Mapped[str | None] = mapped_column(Text)
    output: Mapped[dict[str, Any] | None]
    error: Mapped[str | None] = mapped_column(Text)
    mocked: Mapped[bool] = mapped_column(default=False)
    started_at: Mapped[datetime] = mapped_column(default=utcnow)
    finished_at: Mapped[datetime | None]
    duration_ms: Mapped[int | None]

    __table_args__ = (one_of("status", ExecutionStatus),)


class LLMCall(UUIDPrimaryKey, CreatedAt, Base):
    __tablename__ = "llm_calls"
    workflow_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("workflows.id", ondelete="CASCADE"), index=True
    )
    agent_execution_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("agent_executions.id", ondelete="CASCADE"), index=True
    )
    provider: Mapped[str] = mapped_column(String(40))
    model: Mapped[str] = mapped_column(String(120))
    operation: Mapped[str] = mapped_column(String(40))
    ok: Mapped[bool]
    mocked: Mapped[bool]
    is_fallback: Mapped[bool] = mapped_column(default=False)
    input_tokens: Mapped[int | None]
    output_tokens: Mapped[int | None]
    latency_ms: Mapped[int]
    retries: Mapped[int] = mapped_column(default=0)
    error: Mapped[str | None] = mapped_column(Text)


class ToolDefinition(UUIDPrimaryKey, Timestamps, Base):
    """A copy of the in-code registry, refreshed at start-up. The code is authoritative."""

    __tablename__ = "tool_definitions"
    name: Mapped[str] = mapped_column(String(80), unique=True)
    category: Mapped[str] = mapped_column(String(40))
    description: Mapped[str] = mapped_column(Text)
    permission: Mapped[str] = mapped_column(String(64))
    risk: Mapped[str] = mapped_column(String(20))
    input_schema: Mapped[dict[str, Any]]
    output_schema: Mapped[dict[str, Any]]
    timeout_seconds: Mapped[float]
    max_attempts: Mapped[int]
    audited: Mapped[bool] = mapped_column(default=True)
    is_active: Mapped[bool] = mapped_column(default=True)

    __table_args__ = (one_of("risk", Risk),)


class ToolExecution(UUIDPrimaryKey, Base):
    __tablename__ = "tool_executions"
    workflow_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("workflows.id", ondelete="CASCADE"))
    agent_execution_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("agent_executions.id", ondelete="SET NULL"), index=True
    )
    tool_definition_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("tool_definitions.id", ondelete="RESTRICT"), index=True
    )
    approval_request_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("approval_requests.id", ondelete="RESTRICT"), unique=True
    )
    requested_by_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    tool_name: Mapped[str] = mapped_column(String(80))
    ref: Mapped[str] = mapped_column(String(20))
    arguments: Mapped[dict[str, Any]]
    status: Mapped[str] = mapped_column(String(20), default=ExecutionStatus.RUNNING)
    adapter: Mapped[str | None] = mapped_column(String(40))
    mode: Mapped[str | None] = mapped_column(String(20))
    output: Mapped[dict[str, Any] | None]
    error_code: Mapped[str | None] = mapped_column(String(60))
    error: Mapped[str | None] = mapped_column(Text)
    attempts: Mapped[int] = mapped_column(default=0)
    started_at: Mapped[datetime] = mapped_column(default=utcnow, index=True)
    finished_at: Mapped[datetime | None]
    duration_ms: Mapped[int | None]

    __table_args__ = (
        one_of("status", ExecutionStatus),
        one_of("mode", DataMode),
        UniqueConstraint("workflow_id", "ref"),
    )


hypothesis_evidence = Table(
    "hypothesis_evidence",
    Base.metadata,
    Column("hypothesis_id", ForeignKey("root_cause_hypotheses.id", ondelete="CASCADE"), primary_key=True),
    Column("evidence_id", ForeignKey("investigation_evidence.id", ondelete="CASCADE"), primary_key=True),
    Column("relation", String(20), nullable=False),
    CheckConstraint("relation IN ('supports', 'contradicts')", name="relation_valid"),
)


class InvestigationEvidence(UUIDPrimaryKey, CreatedAt, Base):
    __tablename__ = "investigation_evidence"
    workflow_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workflows.id", ondelete="CASCADE"))
    agent_execution_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("agent_executions.id", ondelete="SET NULL")
    )
    tool_execution_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("tool_executions.id", ondelete="CASCADE"), index=True
    )
    chunk_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("document_chunks.id", ondelete="SET NULL"))
    ref: Mapped[str] = mapped_column(String(20))
    kind: Mapped[str] = mapped_column(String(20))
    source_type: Mapped[str] = mapped_column(String(40))
    statement: Mapped[str] = mapped_column(Text)
    excerpt: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (one_of("kind", EvidenceKind), UniqueConstraint("workflow_id", "ref"))


class RootCauseHypothesis(UUIDPrimaryKey, CreatedAt, Base):
    __tablename__ = "root_cause_hypotheses"
    workflow_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workflows.id", ondelete="CASCADE"), index=True)
    round: Mapped[int]
    rank: Mapped[int]
    title: Mapped[str] = mapped_column(String(300))
    explanation: Mapped[str] = mapped_column(Text)
    model_confidence: Mapped[float]
    confidence: Mapped[float]
    confidence_reason: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20), default=HypothesisStatus.PROPOSED)

    __table_args__ = (
        one_of("status", HypothesisStatus),
        CheckConstraint("confidence BETWEEN 0 AND 1", name="confidence_range"),
        UniqueConstraint("workflow_id", "round", "rank"),
    )


class RemediationPlan(UUIDPrimaryKey, CreatedAt, Base):
    __tablename__ = "remediation_plans"
    workflow_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workflows.id", ondelete="CASCADE"))
    hypothesis_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("root_cause_hypotheses.id", ondelete="SET NULL")
    )
    attempt: Mapped[int]
    summary: Mapped[str] = mapped_column(Text)
    risk_summary: Mapped[str] = mapped_column(Text)
    expected_impact: Mapped[str] = mapped_column(Text)
    prerequisites: Mapped[list[str]]
    manual_steps: Mapped[list[str]]
    status: Mapped[str] = mapped_column(String(20), default=PlanStatus.PROPOSED)
    actions: Mapped[list[RemediationAction]] = relationship(
        lazy="selectin", order_by="RemediationAction.position"
    )

    __table_args__ = (one_of("status", PlanStatus), UniqueConstraint("workflow_id", "attempt"))


class RemediationAction(UUIDPrimaryKey, Base):
    __tablename__ = "remediation_actions"
    plan_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("remediation_plans.id", ondelete="CASCADE"))
    position: Mapped[int]
    tool_name: Mapped[str] = mapped_column(String(80))
    arguments: Mapped[dict[str, Any]]
    risk: Mapped[str] = mapped_column(String(20))
    rationale: Mapped[str] = mapped_column(Text)

    __table_args__ = (one_of("risk", Risk), UniqueConstraint("plan_id", "position"))


class ApprovalRequest(UUIDPrimaryKey, CreatedAt, Base):
    __tablename__ = "approval_requests"
    workflow_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("workflows.id", ondelete="CASCADE"), index=True)
    action_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("remediation_actions.id", ondelete="CASCADE"), unique=True
    )
    requested_by_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    tool_name: Mapped[str] = mapped_column(String(80))
    arguments: Mapped[dict[str, Any]]
    arguments_hash: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(20), default=ApprovalStatus.PENDING)
    expires_at: Mapped[datetime]
    decided_at: Mapped[datetime | None]
    workflow: Mapped[Workflow] = relationship(lazy="joined")
    action: Mapped[RemediationAction] = relationship(lazy="joined")
    requested_by: Mapped[User] = relationship(lazy="joined")
    decision: Mapped[ApprovalDecision | None] = relationship(lazy="selectin", back_populates="request")

    __table_args__ = (
        one_of("status", ApprovalStatus),
        Index("ix_approval_requests_status_expires_at", "status", "expires_at"),
    )


class ApprovalDecision(UUIDPrimaryKey, CreatedAt, Base):
    __tablename__ = "approval_decisions"
    request_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("approval_requests.id", ondelete="CASCADE"), unique=True
    )
    decided_by_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"))
    approved: Mapped[bool]
    comment: Mapped[str | None] = mapped_column(Text)
    request: Mapped[ApprovalRequest] = relationship(back_populates="decision")
    decided_by: Mapped[User] = relationship(lazy="joined")
