"""The final report. It is assembled from saved records, so it cannot contain anything the investigation did not record."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import func, select

from app.database.session import Database
from app.models import AgentExecution, ApprovalRequest, LLMCall, ToolExecution, Workflow
from app.orchestration.state import WorkflowState

OUTCOMES = {
    "resolved": "Resolved. Measurements after the action show recovery.",
    "not_recovered": "Not resolved. Measurements after the action do not show recovery.",
    "execution_failed": "Not resolved. The approved action did not complete.",
    "rejected": "Not resolved. The proposed action was rejected.",
    "expired": "Not resolved. The approval request expired.",
    "no_action": "Not resolved. No registered action fits the evidence.",
}


def _cell(value: Any) -> str:
    return str(value).replace("|", "\\|").replace("\n", " ")


async def build_report(db: Database, workflow_id: uuid.UUID, state: WorkflowState) -> str:
    async with db.session() as s:
        workflow = await s.get_one(Workflow, workflow_id)
        tools = (
            await s.scalars(
                select(ToolExecution)
                .where(ToolExecution.workflow_id == workflow_id)
                .order_by(ToolExecution.started_at)
            )
        ).all()
        approvals = (
            await s.scalars(
                select(ApprovalRequest)
                .where(ApprovalRequest.workflow_id == workflow_id)
                .order_by(ApprovalRequest.created_at)
            )
        ).all()
        agents = await s.scalar(
            select(func.count()).select_from(AgentExecution).where(AgentExecution.workflow_id == workflow_id)
        )
        models = (
            await s.execute(
                select(LLMCall.provider, LLMCall.model, LLMCall.mocked, func.count())
                .where(LLMCall.workflow_id == workflow_id, LLMCall.ok)
                .group_by(LLMCall.provider, LLMCall.model, LLMCall.mocked)
            )
        ).all()
        incident = workflow.incident

    triage, outcome = state["triage"], state["outcome"]
    facts = [e for e in state["evidence"] if e["kind"] == "fact"]
    observations = [e for e in state["evidence"] if e["kind"] == "observation"]
    lines = [f"# {incident.reference}: {incident.title}", ""]
    if any(m.mocked for m in models):
        lines += [
            "> **Mock AI.** Some or all conclusions here come from the rule-based mock, not from a language model.",
            "",
        ]
    if any(t.mode == "simulated" for t in tools):
        lines += [
            "> **Simulated environment.** Measurements and actions come from the demo lab, not from real systems.",
            "",
        ]
    lines += [
        "## Outcome",
        "",
        f"**{OUTCOMES[outcome]}**",
        "",
        f"- Severity: {triage['severity']}",
        f"- Service: {triage['service'] or 'not identified'}",
        f"- Environment: {triage['environment'] or 'not stated'}",
        f"- Type: {triage['incident_type'].replace('_', ' ')}",
        f"- Requested by: {workflow.requested_by.full_name}",
        "",
        "## Facts",
        "",
        "Each quote was found word for word in the recorded tool result it cites.",
        "",
        *[
            f"- **{e['ref']}** ({e['source_type']}, {e['tool_ref']}): {e['statement']}\n  > {_cell(e['excerpt'])}"
            for e in facts
        ],
        "",
        "## Observations",
        "",
        "Readings by an agent, without an exact quote.",
        "",
        *(
            [
                f"- **{e['ref']}** ({e['source_type']}, {e['tool_ref']}): {e['statement']}"
                for e in observations
            ]
            or ["None."]
        ),
        "",
        "## Hypotheses",
        "",
        "Possible causes, ranked. Confidence is an estimate and not proof.",
        "",
    ]
    for h in state["hypotheses"]:
        lines += [
            f"### {h['rank']}. {h['title']} ({h['confidence']:.0%})",
            "",
            h["explanation"],
            "",
            f"- For: {', '.join(h['supporting']) or 'nothing'}",
            f"- Against: {', '.join(h['contradicting']) or 'nothing'}",
            f"- {h['confidence_reason']}",
            "",
        ]
    plan = state.get("remediation")
    if plan:
        lines += [
            "## Remediation",
            "",
            plan["summary"],
            "",
            f"- Risk: {plan['risk_summary']}",
            f"- Expected: {plan['expected_impact']}",
        ]
        lines += [f"- Left for people: {step}" for step in plan["manual_steps"]] + [""]
    if approvals:
        lines += ["| Action | Decision | By | Comment |", "|---|---|---|---|"]
        for a in approvals:
            d = a.decision
            arguments = ", ".join(f"{k}={v}" for k, v in a.arguments.items() if v is not None)
            decision = ("approved" if d.approved else "rejected") if d else a.status
            lines.append(
                f"| {_cell(a.tool_name)} ({_cell(arguments)}) | {decision} | {_cell(d.decided_by.full_name) if d else ''} | {_cell(d.comment or '') if d else ''} |"
            )
        lines.append("")
    verification = state.get("verification")
    if verification:
        lines += [
            "## Confirmed outcome",
            "",
            verification["summary"],
            "",
            "| Service | Measure | Before | After |",
            "|---|---|---|---|",
        ]
        after = {m["service"]: m for m in verification["after"]}
        for b in verification["before"]:
            a_ = after.get(b["service"], {"status": "unknown", "metrics": {}})
            lines.append(f"| {b['service']} | health | {b['status']} | {a_['status']} |")
            for key, value in b["metrics"].items():
                if key in a_["metrics"] and key not in ("replicas", "memory_percent"):
                    lines.append(
                        f"| {b['service']} | {key.replace('_', ' ')} | {value} | {a_['metrics'][key]} |"
                    )
        lines += ["", *[f"- Watch: {c}" for c in verification["remaining_concerns"]], ""]
    lines += [
        "## How this was produced",
        "",
        f"- {agents} agent runs, {len(tools)} tool calls, {sum(t.status not in ('succeeded', 'running') for t in tools)} of them refused or failed",
        *[f"- {m.provider} {m.model}{' (mock)' if m.mocked else ''}: {m[3]} calls" for m in models],
        "",
        "| Ref | Tool | Source | Result |",
        "|---|---|---|---|",
        *[f"| {t.ref} | {t.tool_name} | {t.mode or ''} | {t.status} |" for t in tools],
        "",
    ]
    return "\n".join(lines)


def build_summary(state: WorkflowState) -> str:
    """The short form that later investigations can find: symptoms, cause and fix, without the evidence tables."""
    incident, top = state["incident"], state["hypotheses"][0]
    signals = [
        e["excerpt"]
        for e in state["evidence"]
        if e["kind"] == "fact" and e["ref"] in top["supporting"] and e["source_type"] == "logs"
    ]
    done = [r["detail"] for r in state["execution"]["results"] if r["ok"]]
    return "\n".join(
        [
            f"# {incident['reference']}: {incident['title']}",
            "",
            "## Summary",
            "",
            state["triage"]["summary"],
            *signals[:3],
            "",
            "## Likely cause",
            "",
            f"{top['title']}. {top['explanation']} Confidence was {top['confidence']:.0%}.",
            "",
            "## Resolution",
            "",
            *done,
            state["verification"]["summary"],
            "",
        ]
    )
