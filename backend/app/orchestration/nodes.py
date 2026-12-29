"""One method per workflow step. Agents supply judgement here, plain code supplies every check and side effect."""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timedelta
from typing import Any

from langgraph.types import interrupt
from pydantic import ValidationError
from sqlalchemy import delete, exists, insert, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.agents.agents import AGENTS, RemediationAgent, RootCauseAgent, TriageAgent, VerificationAgent
from app.agents.base import AgentRun, InvestigatorAgent
from app.agents.contracts import Findings, RemediationProposal, RootCauseReport
from app.agents.evidence import calibrate, ground
from app.core.config import Settings
from app.core.errors import AppError, PermissionDeniedError
from app.database.session import Database
from app.models import (
    ApprovalRequest,
    InvestigationEvidence,
    LLMCall,
    RemediationAction,
    RemediationPlan,
    RootCauseHypothesis,
    Service,
    User,
    Workflow,
)
from app.models.base import utcnow
from app.models.enums import ApprovalStatus, HypothesisStatus, IncidentStatus, PlanStatus
from app.models.workflow import hypothesis_evidence
from app.observability.logging import get_logger
from app.orchestration.agent_runner import AgentRunner
from app.orchestration.report import build_report, build_summary
from app.orchestration.state import WorkflowState
from app.rag.service import KnowledgeService
from app.security.principal import Principal
from app.services.audit import record_audit
from app.services.events import EventBus
from app.tools.base import ToolContext, ToolDeps, ToolResult
from app.tools.executor import ToolExecutor, arguments_hash, validation_message

log = get_logger(__name__)
MAX_ACTIONS = 2
WEAK = 0.4


class WorkflowNodes:
    def __init__(
        self,
        settings: Settings,
        db: Database,
        runner: AgentRunner,
        executor: ToolExecutor,
        events: EventBus,
        deps: ToolDeps,
        knowledge: KnowledgeService,
    ) -> None:
        self._settings, self._db, self._agents, self._executor = settings, db, runner, executor
        self._events, self._deps, self._knowledge = events, deps, knowledge

    # -- helpers -----------------------------------------------------------------------------------------------

    async def _principal(self, state: WorkflowState) -> Principal:
        """Read again at every step, so removing someone's access also stops what they started."""
        async with self._db.session() as s:
            workflow = await s.get_one(Workflow, uuid.UUID(state["workflow_id"]))
            user = await s.get_one(User, workflow.requested_by_id)
            if not user.is_active:
                raise PermissionDeniedError("The person who started this investigation no longer has access")
            return Principal.of(user)

    async def _tool(
        self,
        state: WorkflowState,
        name: str,
        arguments: dict[str, Any],
        *,
        agent: str = "workflow",
        approval_id: uuid.UUID | None = None,
    ) -> ToolResult:
        context = ToolContext(
            self._deps, await self._principal(state), uuid.UUID(state["workflow_id"]), agent=agent
        )
        return await self._executor.execute(name, arguments, context, approval_id=approval_id)

    async def _ticket(self, state: WorkflowState, name: str, **arguments: Any) -> None:
        """Ticket updates matter, but a tracker that is down must not end an investigation."""
        result = await self._tool(state, name, {"incident_id": state["incident"]["id"], **arguments})
        if not result.ok:
            log.warning("ticket_update_failed", tool=name, error=result.error)

    @staticmethod
    def _brief(state: WorkflowState) -> dict[str, Any]:
        return {
            "incident": state["incident"],
            "triage": state.get("triage"),
            "round": state.get("round", 1),
            "evidence": [
                {k: e[k] for k in ("ref", "kind", "source_type", "statement", "excerpt", "agent")}
                for e in state.get("evidence", [])
            ],
            "follow_up_questions": state.get("follow_up_questions", []),
            "earlier_attempts": state.get("earlier_attempts", []),
        }

    # -- steps -------------------------------------------------------------------------------------------------

    async def intake(self, state: WorkflowState) -> WorkflowState:
        async with self._db.session() as s:
            incident = (await s.get_one(Workflow, uuid.UUID(state["workflow_id"]))).incident
            data = {
                "id": str(incident.id),
                "reference": incident.reference,
                "title": incident.title,
                "description": incident.description,
                "severity": incident.severity,
                "environment": incident.environment,
                "service": incident.service.name if incident.service else None,
                "created_at": incident.created_at.isoformat(),
            }
        update_: WorkflowState = {
            "incident": data,
            "round": 0,
            "attempt": 0,
            "evidence": [],
            "hypotheses": [],
        }
        await self._ticket(
            {**state, **update_}, "change_incident_status", status=IncidentStatus.INVESTIGATING
        )
        return update_

    async def triage(self, state: WorkflowState) -> WorkflowState:
        async with self._db.session() as s:
            services = [
                {"name": x.name, "kind": x.kind, "description": x.description, "environment": x.environment}
                for x in await s.scalars(select(Service).order_by(Service.name))
            ]
        agent = AGENTS["triage_agent"]
        assert isinstance(agent, TriageAgent)
        report, _ = await self._agents.run(
            agent.name,
            uuid.UUID(state["workflow_id"]),
            await self._principal(state),
            1,
            lambda run: agent.triage(run, state["incident"], services),
            lambda r: r.summary,
        )
        data = report.model_dump(mode="json")
        if data["service"] not in {x["name"] for x in services}:
            if data["service"]:
                data["missing_information"].append(
                    f"The ticket seems to mean '{data['service']}', which is not in the catalogue"
                )
            data["service"] = None
        async with self._db.session() as s:
            await s.execute(
                update(Workflow).where(Workflow.id == uuid.UUID(state["workflow_id"])).values(triage=data)
            )
        await self._ticket(
            state,
            "update_incident",
            **{
                k: v
                for k, v in {
                    "severity": data["severity"],
                    "incident_type": data["incident_type"],
                    "environment": data["environment"],
                    "service": data["service"],
                }.items()
                if v
            },
        )
        return {"triage": data}

    async def plan(self, state: WorkflowState) -> WorkflowState:
        round_ = state.get("round", 0) + 1
        agent = AGENTS["triage_agent"]
        assert isinstance(agent, TriageAgent)
        plan, _ = await self._agents.run(
            agent.name,
            uuid.UUID(state["workflow_id"]),
            await self._principal(state),
            round_,
            lambda run: agent.plan(run, {**self._brief(state), "round": round_}),
            lambda p: p.reasoning,
        )
        tasks = {t.agent: t.model_dump() for t in plan.tasks}  # one task per investigator
        return {"round": round_, "plan": {"reasoning": plan.reasoning, "tasks": list(tasks.values())}}

    async def investigate(self, name: str, state: WorkflowState) -> WorkflowState:
        agent = AGENTS[name]
        assert isinstance(agent, InvestigatorAgent)
        brief = {**self._brief(state), "objective": state["objective"]}

        async def work(run: AgentRun) -> Findings:
            return await agent.investigate(run, brief)

        findings, toolbox = await self._agents.run(
            name,
            uuid.UUID(state["workflow_id"]),
            await self._principal(state),
            state["round"],
            work,
            lambda f: f.summary,
        )
        accepted, rejected = ground(name, findings, toolbox.results)
        if rejected:
            await self._events.emit(
                uuid.UUID(state["workflow_id"]), "evidence.rejected", name, items=rejected
            )
        return {
            "findings": [
                {"round": state["round"], "agent": name, "accepted": accepted, "gaps": findings.gaps}
            ]
        }

    async def aggregate(self, state: WorkflowState) -> WorkflowState:
        workflow_id = uuid.UUID(state["workflow_id"])
        ordered = sorted(state.get("findings", []), key=lambda f: (f["round"], f["agent"]))
        evidence: list[dict[str, Any]] = []
        seen: set[tuple[str, str]] = set()
        for finding in ordered:
            for item in finding["accepted"]:
                key = (item["tool_ref"], (item["excerpt"] or item["statement"]).lower())
                if key not in seen:
                    seen.add(key)
                    evidence.append({**item, "ref": f"E{len(evidence) + 1}"})
        async with self._db.session() as s:
            have = set(
                await s.scalars(
                    select(InvestigationEvidence.ref).where(InvestigationEvidence.workflow_id == workflow_id)
                )
            )
            s.add_all(
                InvestigationEvidence(
                    workflow_id=workflow_id,
                    tool_execution_id=uuid.UUID(e["tool_execution_id"]),
                    ref=e["ref"],
                    kind=e["kind"],
                    chunk_id=uuid.UUID(e["chunk_id"]) if e["chunk_id"] else None,
                    source_type=e["source_type"],
                    statement=e["statement"],
                    excerpt=e["excerpt"],
                )
                for e in evidence
                if e["ref"] not in have
            )
        facts = sum(e["kind"] == "fact" for e in evidence)
        await self._events.emit(
            workflow_id,
            "evidence.collected",
            total=len(evidence),
            facts=facts,
            observations=len(evidence) - facts,
        )
        return {"evidence": evidence}

    async def root_cause(self, state: WorkflowState) -> WorkflowState:
        workflow_id, round_ = uuid.UUID(state["workflow_id"]), state["round"] + state.get("attempt", 0)
        agent = AGENTS["root_cause_agent"]
        assert isinstance(agent, RootCauseAgent)
        brief = self._brief(state)
        report, _ = await self._agents.run(
            agent.name,
            workflow_id,
            await self._principal(state),
            round_,
            lambda run: agent.analyse(run, brief),
            lambda r: r.hypotheses[0].title,
        )
        hypotheses = await self._save_hypotheses(
            workflow_id, round_, report, {e["ref"]: e for e in state["evidence"]}
        )
        await self._events.emit(
            workflow_id,
            "hypotheses.ranked",
            agent.name,
            hypotheses=hypotheses,
            correlation=report.correlation,
        )
        more = (
            state["round"] < self._settings.max_investigation_rounds
            and not state.get("earlier_attempts")
            and (
                (report.needs_more_evidence and bool(report.follow_up_questions))
                or hypotheses[0]["confidence"] < WEAK
            )
        )
        questions = report.follow_up_questions or [
            "What else changed or failed at the time the incident started?"
        ]
        return {
            "hypotheses": hypotheses,
            "needs_more_evidence": more,
            "follow_up_questions": questions if more else [],
        }

    async def _save_hypotheses(
        self,
        workflow_id: uuid.UUID,
        round_: int,
        report: RootCauseReport,
        evidence: dict[str, dict[str, Any]],
    ) -> list[dict[str, Any]]:
        judged = sorted(
            ((h, *calibrate(h, evidence)) for h in report.hypotheses[:3]), key=lambda x: x[1], reverse=True
        )
        out = []
        async with self._db.session() as s:
            # A step that is replayed after a crash replaces what its first run saved.
            await s.execute(
                delete(RootCauseHypothesis).where(
                    RootCauseHypothesis.workflow_id == workflow_id, RootCauseHypothesis.round == round_
                )
            )
            await s.execute(
                update(RootCauseHypothesis)
                .where(RootCauseHypothesis.workflow_id == workflow_id)
                .values(status=HypothesisStatus.SUPERSEDED)
            )
            ids = dict(
                (
                    await s.execute(
                        select(InvestigationEvidence.ref, InvestigationEvidence.id).where(
                            InvestigationEvidence.workflow_id == workflow_id
                        )
                    )
                )
                .tuples()
                .all()
            )
            for rank, (h, confidence, reason, supporting, contradicting) in enumerate(judged, 1):
                row = RootCauseHypothesis(
                    workflow_id=workflow_id,
                    round=round_,
                    rank=rank,
                    title=h.title[:300],
                    explanation=h.explanation,
                    model_confidence=h.confidence,
                    confidence=confidence,
                    confidence_reason=reason,
                )
                s.add(row)
                await s.flush()
                links = [
                    {"hypothesis_id": row.id, "evidence_id": ids[r], "relation": relation}
                    for relation, refs in (("supports", supporting), ("contradicts", contradicting))
                    for r in refs
                ]
                if links:
                    await s.execute(insert(hypothesis_evidence), links)
                out.append(
                    {
                        "id": str(row.id),
                        "rank": rank,
                        "title": row.title,
                        "explanation": h.explanation,
                        "confidence": confidence,
                        "confidence_reason": reason,
                        "supporting": supporting,
                        "contradicting": contradicting,
                    }
                )
        return out

    async def remediation(self, state: WorkflowState) -> WorkflowState:
        workflow_id, attempt = uuid.UUID(state["workflow_id"]), state.get("attempt", 0) + 1
        principal = await self._principal(state)
        agent = AGENTS["remediation_agent"]
        assert isinstance(agent, RemediationAgent)
        brief = {
            **self._brief(state),
            "hypotheses": state["hypotheses"],
            "current_state": await self._current_state(state),
            "available_actions": [
                {
                    "name": t.name,
                    "description": t.description,
                    "arguments": t.input_model.model_json_schema()["properties"],
                }
                for t in self._executor.registry.actions()
                if principal.can(t.permission)
            ],
        }
        valid: list[dict[str, Any]] = []
        problems: list[str] = []

        async def work(run: AgentRun) -> RemediationProposal:
            nonlocal valid, problems
            proposal = await agent.propose(run, brief, [])
            valid, problems = self._check_actions(proposal, principal, state)
            if problems:
                proposal = await agent.propose(run, brief, problems)
                valid, problems = self._check_actions(proposal, principal, state)
            return proposal

        proposal, _ = await self._agents.run(
            agent.name, workflow_id, principal, attempt, work, lambda p: p.summary
        )
        if problems:  # a partly valid plan is not run, because its steps may depend on each other
            valid = []
            await self._events.emit(workflow_id, "plan.refused", agent.name, problems=problems)
        plan = await self._save_plan(state, workflow_id, attempt, proposal, valid, principal)
        await self._events.emit(workflow_id, "plan.proposed", agent.name, plan=plan)
        if valid:
            await self._ticket(state, "change_incident_status", status=IncidentStatus.AWAITING_APPROVAL)
        result: WorkflowState = {"attempt": attempt, "remediation": plan}
        if not valid:
            result["approval"] = "not_needed"
            result["outcome"] = "not_recovered" if state.get("earlier_attempts") else "no_action"
        return result

    async def _current_state(self, state: WorkflowState) -> dict[str, Any]:
        """Exact versions, settings and limits, so that a plan can name them instead of saying "the previous one"."""
        service = (state.get("triage") or {}).get("service")
        if not service:
            return {}
        out = {}
        for key, tool in (
            ("status", "get_service_status"),
            ("deployments", "get_deployments"),
            ("config", "get_service_config"),
        ):
            result = await self._tool(state, tool, {"service": service}, agent="remediation_agent")
            out[key] = result.output if result.ok else {"error": result.error}
        return out

    def _check_actions(
        self, proposal: RemediationProposal, principal: Principal, state: WorkflowState
    ) -> tuple[list[dict[str, Any]], list[str]]:
        valid, problems = [], []
        failed = {arguments_hash(a["tool_name"], a["arguments"]) for a in state.get("earlier_attempts", [])}
        if len(proposal.actions) > MAX_ACTIONS:
            problems.append(f"At most {MAX_ACTIONS} actions are allowed")
        for action in proposal.actions[:MAX_ACTIONS]:
            spec = self._executor.registry.get(action.tool_name)
            if spec is None or spec not in self._executor.registry.actions():
                problems.append(f"{action.tool_name} is not an available action")
                continue
            if not principal.can(spec.permission):
                problems.append(f"The person who started this investigation may not request {spec.name}")
                continue
            try:
                parsed = spec.input_model.model_validate({a.name: a.value for a in action.arguments})
            except ValidationError as exc:
                problems.append(f"{spec.name}: {validation_message(exc)}")
                continue
            arguments = parsed.model_dump(mode="json")
            if arguments_hash(spec.name, arguments) in failed:
                problems.append(f"{spec.name} with these arguments was already tried and did not help")
                continue
            valid.append(
                {
                    "tool_name": spec.name,
                    "arguments": arguments,
                    "risk": spec.risk.value,
                    "rationale": action.rationale,
                }
            )
        return valid, problems

    async def _save_plan(
        self,
        state: WorkflowState,
        workflow_id: uuid.UUID,
        attempt: int,
        proposal: RemediationProposal,
        actions: list[dict[str, Any]],
        principal: Principal,
    ) -> dict[str, Any]:
        rank = min(proposal.hypothesis_rank, len(state["hypotheses"]))
        async with self._db.session() as s:
            await s.execute(
                delete(RemediationPlan).where(
                    RemediationPlan.workflow_id == workflow_id, RemediationPlan.attempt == attempt
                )
            )
            plan = RemediationPlan(
                workflow_id=workflow_id,
                attempt=attempt,
                hypothesis_id=uuid.UUID(state["hypotheses"][rank - 1]["id"]),
                summary=proposal.summary,
                risk_summary=proposal.risk_summary,
                expected_impact=proposal.expected_impact,
                prerequisites=proposal.prerequisites,
                manual_steps=proposal.manual_steps,
            )
            s.add(plan)
            await s.flush()
            expires = await self._request_decisions(s, workflow_id, plan.id, actions, principal)
            return {
                "id": str(plan.id),
                "hypothesis_id": str(plan.hypothesis_id),
                "summary": plan.summary,
                "risk_summary": plan.risk_summary,
                "expected_impact": plan.expected_impact,
                "prerequisites": plan.prerequisites,
                "manual_steps": plan.manual_steps,
                "actions": actions,
                "expires_at": expires.isoformat(),
            }

    async def _request_decisions(
        self,
        s: AsyncSession,
        workflow_id: uuid.UUID,
        plan_id: uuid.UUID,
        actions: list[dict[str, Any]],
        principal: Principal,
    ) -> datetime:
        """Save the actions, and for each one a request that is bound to its exact arguments."""
        expires = utcnow() + timedelta(minutes=self._settings.approval_ttl_minutes)
        for position, a in enumerate(actions, 1):
            row = RemediationAction(plan_id=plan_id, position=position, **a)
            s.add(row)
            await s.flush()
            request = ApprovalRequest(
                workflow_id=workflow_id,
                action_id=row.id,
                requested_by_id=principal.user_id,
                tool_name=a["tool_name"],
                arguments=a["arguments"],
                arguments_hash=arguments_hash(a["tool_name"], a["arguments"]),
                expires_at=expires,
            )
            s.add(request)
            await s.flush()
            a["approval_id"] = str(request.id)
            record_audit(
                s,
                actor=principal,
                action="approval.request",
                resource_type="approval",
                resource_id=request.id,
                workflow_id=workflow_id,
                details={"tool": a["tool_name"], "arguments": a["arguments"]},
            )
        return expires

    async def approval(self, state: WorkflowState) -> WorkflowState:
        """Wait for people. What counts is the approval table, never the value the workflow was resumed with."""
        ids = [uuid.UUID(a["approval_id"]) for a in state["remediation"]["actions"]]
        while True:
            async with self._db.session() as s:
                requests = (await s.scalars(select(ApprovalRequest).where(ApprovalRequest.id.in_(ids)))).all()
                statuses = {r.status for r in requests}
            if statuses & {ApprovalStatus.REJECTED, ApprovalStatus.CANCELLED}:
                return await self._declined(state, "rejected")
            if ApprovalStatus.EXPIRED in statuses:
                return await self._declined(state, "expired")
            if statuses <= {ApprovalStatus.APPROVED, ApprovalStatus.CONSUMED}:
                async with self._db.session() as s:
                    await s.execute(
                        update(RemediationPlan)
                        .where(RemediationPlan.id == uuid.UUID(state["remediation"]["id"]))
                        .values(status=PlanStatus.APPROVED)
                    )
                return {"approval": "approved"}
            interrupt({"waiting_for": "approval", "approval_ids": [str(i) for i in ids]})

    async def _declined(self, state: WorkflowState, outcome: Any) -> WorkflowState:
        async with self._db.session() as s:
            await s.execute(
                update(RemediationPlan)
                .where(RemediationPlan.id == uuid.UUID(state["remediation"]["id"]))
                .values(status=PlanStatus.REJECTED)
            )
        return {"approval": outcome, "outcome": outcome}

    async def _measure(self, state: WorkflowState) -> list[dict[str, Any]]:
        services = {a["arguments"]["service"] for a in state["remediation"]["actions"]}
        if service := (state.get("triage") or {}).get("service"):
            services.add(service)
        out = []
        for name in sorted(services):
            health = await self._tool(
                state, "check_api_health", {"service": name}, agent="verification_agent"
            )
            metrics = await self._tool(
                state, "query_metrics", {"service": name, "minutes": 1}, agent="verification_agent"
            )
            out.append(
                {
                    "service": name,
                    "status": health.output["status"] if health.ok and health.output else "unknown",
                    "detail": health.output["detail"] if health.ok and health.output else health.error,
                    "metrics": {k: v["last"] for k, v in metrics.output["summary"].items()}
                    if metrics.ok and metrics.output
                    else {},
                    "measured_at": utcnow().isoformat(),
                    "refs": [health.ref, metrics.ref],
                }
            )
        return out

    async def baseline(self, state: WorkflowState) -> WorkflowState:
        """Its own step, so that a replay of the action step cannot overwrite the numbers from before the action."""
        await self._ticket(state, "change_incident_status", status=IncidentStatus.REMEDIATING)
        return {"before": await self._measure(state)}

    async def execute(self, state: WorkflowState) -> WorkflowState:
        plan = state["remediation"]
        results: list[dict[str, Any]] = []
        for action in plan["actions"]:
            result = await self._tool(
                state, action["tool_name"], action["arguments"], approval_id=uuid.UUID(action["approval_id"])
            )
            results.append(
                {
                    "tool_name": action["tool_name"],
                    "arguments": action["arguments"],
                    "ok": result.ok,
                    "ref": result.ref,
                    "detail": (result.output or {}).get("detail") if result.ok else result.error,
                    "error_code": result.error_code,
                    "mode": str(result.mode),
                }
            )
            if not result.ok:
                break
        ok = all(r["ok"] for r in results)
        async with self._db.session() as s:
            await s.execute(
                update(RemediationPlan)
                .where(RemediationPlan.id == uuid.UUID(plan["id"]))
                .values(status=PlanStatus.EXECUTED if ok else PlanStatus.FAILED)
            )
        # Even a failed or unclear action is followed by a measurement, because it may have had an effect.
        return {"execution": {"ok": ok, "results": results}}

    async def verify(self, state: WorkflowState) -> WorkflowState:
        workflow_id = uuid.UUID(state["workflow_id"])
        checks: list[list[dict[str, Any]]] = []
        for _ in range(self._settings.verification_checks):
            await asyncio.sleep(self._settings.verification_interval_seconds)
            checks.append(await self._measure(state))
            await self._events.emit(
                workflow_id, "verification.check", "verification_agent", check=len(checks), after=checks[-1]
            )
        # Healthy once can be luck. The last two checks in a row must be healthy for every service.
        measured = all(m["status"] == "healthy" for check in checks[-2:] for m in check)
        agent = AGENTS["verification_agent"]
        assert isinstance(agent, VerificationAgent)
        brief = {
            **self._brief(state),
            "action": state["execution"],
            "before": state["before"],
            "after": checks[-1],
            "services": [m["service"] for m in checks[-1]],
            "healthy_in_last_two_checks": measured,
        }
        opinion, _ = await self._agents.run(
            agent.name,
            workflow_id,
            await self._principal(state),
            state["attempt"],
            lambda run: agent.verify(run, brief),
            lambda o: o.summary,
        )
        recovered = measured and opinion.recovered  # the agent can veto a recovery, it cannot declare one
        verification = {
            "recovered": recovered,
            "healthy_in_last_two_checks": measured,
            "agent_agrees": opinion.recovered == measured,
            "summary": opinion.summary,
            "remaining_concerns": opinion.remaining_concerns,
            "before": state["before"],
            "after": checks[-1],
            "checks": len(checks),
        }
        tools = [r["tool_name"] for r in state["execution"]["results"]]
        async with self._db.session() as s:
            await s.execute(
                update(Workflow).where(Workflow.id == workflow_id).values(verification=verification)
            )
            # A restart clears many kinds of fault, so recovery after one says little about the cause.
            if recovered and tools != ["restart_service"]:
                await s.execute(
                    update(RootCauseHypothesis)
                    .where(RootCauseHypothesis.id == uuid.UUID(state["remediation"]["hypothesis_id"]))
                    .values(status=HypothesisStatus.CONFIRMED)
                )
        await self._events.emit(workflow_id, "verification.finished", agent.name, **verification)
        attempts = [
            {
                "tool_name": r["tool_name"],
                "arguments": r["arguments"],
                "applied": r["ok"],
                "recovered": recovered,
                "result": opinion.summary,
            }
            for r in state["execution"]["results"]
        ]
        outcome = (
            "resolved" if recovered else "not_recovered" if state["execution"]["ok"] else "execution_failed"
        )
        return {"verification": verification, "earlier_attempts": attempts, "outcome": outcome}  # type: ignore[typeddict-item]

    async def incident_update(self, state: WorkflowState) -> WorkflowState:
        outcome = state["outcome"]
        top = state["hypotheses"][0]
        done = "; ".join(
            r["detail"] or r["tool_name"] for r in state.get("execution", {}).get("results", []) if r["ok"]
        )
        text = {
            "resolved": f"Recovered after: {done}.",
            "not_recovered": f"Not recovered after: {done or 'no further action'}. A person needs to take over.",
            "execution_failed": "The approved action did not complete. A person needs to take over.",
            "rejected": "The proposed action was rejected. A person needs to take over.",
            "expired": "Nobody decided on the proposed action in time. A person needs to take over.",
            "no_action": "No registered action fits the evidence. A person needs to take over.",
        }[outcome]
        comment = (
            f"{text}\nMost likely cause ({top['confidence']:.0%} confidence, not proven): {top['title']}"
        )
        await self._ticket(state, "add_incident_comment", body=comment)
        status = IncidentStatus.RESOLVED if outcome == "resolved" else IncidentStatus.ESCALATED
        await self._ticket(state, "change_incident_status", status=status, resolution=text)
        return {}

    async def _used_mock(self, workflow_id: uuid.UUID) -> bool:
        async with self._db.session() as s:
            return bool(
                await s.scalar(select(exists().where(LLMCall.workflow_id == workflow_id, LLMCall.mocked)))
            )

    async def report(self, state: WorkflowState) -> WorkflowState:
        workflow_id = uuid.UUID(state["workflow_id"])
        markdown = await build_report(self._db, workflow_id, state)
        async with self._db.session() as s:
            await s.execute(
                update(Workflow)
                .where(Workflow.id == workflow_id)
                .values(report_markdown=markdown, outcome=state["outcome"])
            )
        if state["outcome"] == "resolved" and not await self._used_mock(workflow_id):
            # Resolved incidents become searchable, so the next investigation can find them. Conclusions of the mock are
            # left out, because a real model could later mistake them for experience.
            try:
                await self._knowledge.ingest(
                    filename=f"{state['incident']['reference']}-report.md",
                    data=build_summary(state).encode(),
                    category="incident_report",
                    source="opspilot",
                    extra={"workflow_id": str(workflow_id)},
                )
            except AppError as exc:
                log.warning("report_not_indexed", error=exc.message)
        await self._events.emit(workflow_id, "report.ready", outcome=state["outcome"])
        return {}
