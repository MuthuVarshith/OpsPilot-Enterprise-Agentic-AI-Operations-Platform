from __future__ import annotations

from operator import add
from typing import Annotated, Any, Literal, TypedDict

Outcome = Literal["resolved", "not_recovered", "rejected", "expired", "no_action", "execution_failed"]


class WorkflowState(TypedDict, total=False):
    """Shared state. It holds only JSON-compatible values, because it is checkpointed after every step.

    Fields with a reducer can be written by parallel branches. Every other field has a single writer at any one time.
    """

    workflow_id: str
    incident: dict[str, Any]
    triage: dict[str, Any]
    round: int
    plan: dict[str, Any]
    objective: str  # set per branch when the investigators are fanned out
    findings: Annotated[list[dict[str, Any]], add]
    evidence: list[dict[str, Any]]
    hypotheses: list[dict[str, Any]]
    needs_more_evidence: bool
    follow_up_questions: list[str]
    attempt: int
    remediation: dict[str, Any]
    approval: Literal["not_needed", "approved", "rejected", "expired"]
    before: list[dict[str, Any]]
    execution: dict[str, Any]
    earlier_attempts: Annotated[list[dict[str, Any]], add]
    verification: dict[str, Any]
    outcome: Outcome
