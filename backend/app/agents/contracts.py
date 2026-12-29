"""What each agent must return. These models are sent to the provider as JSON Schema and validated on the way back."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from app.models.enums import IncidentType, Severity

Investigator = Literal["log_agent", "infra_agent", "knowledge_agent"]


class TriageReport(BaseModel):
    summary: str = Field(
        description="One or two sentences on what is happening, using only what the ticket says"
    )
    severity: Severity
    severity_reason: str
    service: str | None = Field(
        description="Exact name from the service catalogue, or null if the ticket does not point to one"
    )
    environment: str | None = Field(description="Such as production or staging, or null if not stated")
    incident_type: IncidentType
    symptoms: list[str]
    missing_information: list[str] = Field(description="What a responder would still want to know")


class PlannedTask(BaseModel):
    agent: Investigator
    objective: str = Field(description="What this agent should find out")


class InvestigationPlan(BaseModel):
    reasoning: str
    tasks: list[PlannedTask] = Field(min_length=1)


class Finding(BaseModel):
    statement: str = Field(description="What this shows, in one sentence")
    tool_ref: str = Field(description="The ref of the tool result it comes from, such as T3")
    excerpt: str | None = Field(
        description="Text copied character for character from that tool result, or null"
    )


class Findings(BaseModel):
    summary: str
    findings: list[Finding]
    gaps: list[str] = Field(description="What could not be established")


class Hypothesis(BaseModel):
    title: str = Field(description="The cause in one short sentence")
    explanation: str = Field(
        description="How this cause leads to the symptoms, and how the events line up in time"
    )
    confidence: float = Field(ge=0, le=1)
    supporting: list[str] = Field(description="Evidence refs, such as E1")
    contradicting: list[str] = Field(description="Evidence refs that speak against it")


class RootCauseReport(BaseModel):
    correlation: str = Field(description="The order of events across sources")
    hypotheses: list[Hypothesis] = Field(min_length=1, description="Most likely first")
    needs_more_evidence: bool
    follow_up_questions: list[str]


class ActionArgument(BaseModel):
    name: str
    value: str


class ProposedAction(BaseModel):
    tool_name: str
    arguments: list[ActionArgument]
    rationale: str = Field(description="Why this action addresses the cause")


class RemediationProposal(BaseModel):
    summary: str
    hypothesis_rank: int = Field(ge=1, description="Rank of the hypothesis this plan addresses")
    actions: list[ProposedAction] = Field(description="Registered actions, in order. Empty if none fits")
    risk_summary: str
    expected_impact: str
    prerequisites: list[str]
    manual_steps: list[str] = Field(description="Work for people that no registered action covers")


class VerificationOpinion(BaseModel):
    recovered: bool = Field(description="Whether the measurements show that the incident is over")
    summary: str
    remaining_concerns: list[str]


class ReproductionTest(BaseModel):
    understanding: str = Field(description="In one or two sentences: what goes wrong and what should happen")
    expected_quote: str | None = Field(
        description="The words of the ticket that say what should happen, copied exactly. Null if it does not say so"
    )
    test_code: str | None = Field(
        description="A complete pytest file, without a code fence. Null only if the ticket lacks information"
    )
    not_enough_information: str | None = Field(
        description="What the tester has to add before a test can be written, or null"
    )


class CodeEdit(BaseModel):
    path: str
    old: str = Field(description="The passage to replace, copied exactly, whole lines with their indentation")
    new: str = Field(description="The text that takes its place")


class FixProposal(BaseModel):
    cause: str = Field(description="One sentence: what the code does wrong")
    path: str = Field(description="The file with the faulty code")
    faulty_code: str = Field(description="The faulty line or lines, copied exactly from that file")
    explanation: str = Field(description="Why this makes the test fail, and what the change does about it")
    edits: list[CodeEdit] = Field(description="At most a few small edits. Empty if there is no correct fix")
    risk: str = Field(description="What else could behave differently after the change")
