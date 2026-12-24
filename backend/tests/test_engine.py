"""Pausing, resuming, cancelling, retrying and recovering workflows."""

from __future__ import annotations

import asyncio
import uuid
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import func, select, update

from app.container import Container
from app.core.errors import IntegrationError
from app.integrations.lab import LabInfrastructure, LabLogs, LabMetrics
from app.llm.interfaces.types import LLMRequest, RateLimitError
from app.llm.providers.mock import MockProvider
from app.llm.router import LLMRouter
from app.models import InvestigationEvidence, ToolExecution, Workflow, WorkflowCheckpoint
from app.models.base import utcnow
from tests.conftest import Api, Start, pending, running, signed_in, until


class Script(MockProvider):
    """The mock, with a chance to fail or to answer differently for chosen tasks."""

    def __init__(self) -> None:
        self.fail: set[str] = set()
        self.calls: list[str] = []
        self.change: dict[str, Any] = {}
        self.hold: dict[str, asyncio.Event] = {}

    async def reached(self, task: str) -> None:
        async with asyncio.timeout(20):
            while task not in self.calls:  # noqa: ASYNC110
                await asyncio.sleep(0.02)

    async def _before(self, request: LLMRequest) -> None:
        self.calls.append(request.task)
        if event := self.hold.get(request.task):
            await event.wait()
        if request.task in self.fail:
            raise RateLimitError("quota used up", exhausted=True)

    async def generate_structured(self, request, schema):
        await self._before(request)
        reply = await super().generate_structured(request, schema)
        if edit := self.change.get(schema.__name__):
            reply.data = edit(reply.data, request)
        return reply

    async def generate_with_tools(self, request, tools):
        await self._before(request)
        return await super().generate_with_tools(request, tools)


@pytest.fixture
async def scripted(container: Container, lab_app):
    script = Script()
    async with running(lab_app, llm=LLMRouter(script, max_retries=0), max_remediation_attempts=2) as c:
        yield c, script, await signed_in(c, "operator"), await signed_in(c, "approver")


async def begin(api: Api, scenario: str = "http-500") -> str:
    return (await api.ok("POST", f"/demo/scenarios/{scenario}/start"))["workflow_id"]


async def test_quota_pauses_and_resume_does_not_repeat_finished_branches(scripted):
    c, script, operator, approver = scripted
    script.fail = {"infra_agent"}
    workflow_id = await begin(operator)
    await c.engine.wait_idle(uuid.UUID(workflow_id))
    w = await operator.ok("GET", f"/workflows/{workflow_id}")
    assert w["status"] == "paused"
    assert "quota used up" in w["status_reason"]
    assert next(a for a in w["agents"] if a["agent"] == "infra_agent")["status"] == "failed"
    done = [a["agent"] for a in w["agents"] if a["status"] == "succeeded"]

    script.fail, script.calls = set(), []
    c.llm._blocked_until.clear()
    await operator.ok("POST", f"/workflows/{workflow_id}/resume")
    w = await until(operator, workflow_id, "waiting_approval")
    assert "triage_agent" not in script.calls
    for agent in done:
        assert [a["agent"] for a in w["agents"]].count(agent) == done.count(agent), f"{agent} ran again"
    await approver.ok("POST", f"/approvals/{pending(w)['id']}/approve", json={})
    assert (await until(operator, workflow_id, "completed"))["outcome"] == "resolved"


async def test_a_waiting_workflow_survives_a_restart(
    container: Container, lab_app, start: Start, operator: Api, approver: Api
):
    w = await start("auth-failure")
    # The decision is saved, and the process "dies" before it can continue. Another process finds the workflow.
    from tests.test_safety import principal

    await container.approvals.decide(
        await principal(container, "approver"), uuid.UUID(pending(w)["id"]), approve=True, comment=None
    )
    async with running(lab_app) as other:
        await other.engine.sweep()
        await other.engine.wait_idle(uuid.UUID(w["id"]))
    assert (await operator.ok("GET", f"/workflows/{w['id']}"))["outcome"] == "resolved"


async def test_an_abandoned_run_is_taken_over(scripted, lab_app):
    c, script, operator, _ = scripted
    script.hold["root_cause_agent"] = asyncio.Event()
    workflow_id = await begin(operator)
    await script.reached("root_cause_agent")
    await c.engine.stop()  # like a process that is shut down in the middle of a step
    w = await operator.ok("GET", f"/workflows/{workflow_id}")
    assert w["status"] == "running"
    async with running(lab_app) as other:
        await other.engine.sweep()
        await other.engine.wait_idle(uuid.UUID(workflow_id))
    w = await operator.ok("GET", f"/workflows/{workflow_id}")
    assert w["status"] == "waiting_approval"
    agents = [a["agent"] for a in w["agents"]]
    assert agents.count("log_agent") == 1
    assert agents.count("root_cause_agent") == 2
    await operator.ok("POST", f"/workflows/{workflow_id}/cancel")


async def test_a_live_lease_is_respected(start: Start, container: Container, operator: Api):
    w = await start("http-500")
    async with container.db.session() as s:
        await s.execute(
            update(Workflow)
            .where(Workflow.id == uuid.UUID(w["id"]))
            .values(status="running", runner_id="another-process", heartbeat_at=utcnow())
        )
    assert await container.engine._claim(uuid.UUID(w["id"])) is None
    async with container.db.session() as s:
        await s.execute(
            update(Workflow)
            .where(Workflow.id == uuid.UUID(w["id"]))
            .values(heartbeat_at=utcnow() - timedelta(minutes=5))
        )
    assert await container.engine._claim(uuid.UUID(w["id"])) is not None
    async with container.db.session() as s:
        await s.execute(
            update(Workflow)
            .where(Workflow.id == uuid.UUID(w["id"]))
            .values(status="waiting_approval", runner_id=None)
        )


async def test_cancel_while_running_and_while_waiting(scripted):
    c, script, operator, _ = scripted
    script.hold["log_agent"] = asyncio.Event()
    workflow_id = await begin(operator)
    await script.reached("log_agent")
    await operator.ok("POST", f"/workflows/{workflow_id}/cancel")
    w = await operator.ok("GET", f"/workflows/{workflow_id}")
    assert w["status"] == "cancelled"
    assert next(a for a in w["agents"] if a["agent"] == "log_agent")["status"] == "cancelled"
    await operator.fails(409, "POST", f"/workflows/{workflow_id}/resume")

    script.hold.clear()
    workflow_id = await begin(operator)
    w = await until(operator, workflow_id, "waiting_approval")
    await operator.ok("POST", f"/workflows/{workflow_id}/cancel")
    w = await operator.ok("GET", f"/workflows/{workflow_id}")
    assert (w["status"], w["approvals"][0]["status"]) == ("cancelled", "cancelled")


async def test_wrong_fix_is_detected_and_replanned(scripted):
    """A restart does nothing against too much traffic. Verification has to notice, and the next plan must differ."""
    _, script, operator, approver = scripted

    def restart_first(plan, request):
        if not request.context["earlier_attempts"]:
            plan.actions[0].tool_name = "restart_service"
            plan.actions[0].arguments = [a for a in plan.actions[0].arguments if a.name == "service"]
        return plan

    script.change["RemediationProposal"] = restart_first
    workflow_id = await begin(operator, "high-cpu")
    w = await until(operator, workflow_id, "waiting_approval")
    assert pending(w)["tool_name"] == "restart_service"
    first = pending(w)["id"]
    await approver.ok("POST", f"/approvals/{first}/approve", json={})
    while True:
        w = await until(operator, workflow_id, "waiting_approval")
        if any(a["status"] == "pending" for a in w["approvals"]):
            break
        await asyncio.sleep(0.03)
    assert w["verification"]["recovered"] is False
    second = pending(w)
    assert second["id"] != first and second["tool_name"] == "scale_service"
    await approver.ok("POST", f"/approvals/{second['id']}/approve", json={})
    w = await until(operator, workflow_id, "completed")
    assert w["outcome"] == "resolved"
    assert [p["attempt"] for p in w["plans"]] == [2, 1]


async def test_repeated_failure_is_escalated(scripted):
    _, script, operator, approver = scripted

    def useless(plan, request):
        plan.actions[0].tool_name = "scale_service"
        replicas = "4" if request.context["earlier_attempts"] else "3"
        plan.actions[0].arguments = [
            type(plan.actions[0].arguments[0])(name="service", value="orders-api"),
            type(plan.actions[0].arguments[0])(name="replicas", value=replicas),
        ]
        return plan

    script.change["RemediationProposal"] = useless
    workflow_id = await begin(operator)
    for _ in range(2):
        while True:
            w = await until(operator, workflow_id, "waiting_approval")
            if any(a["status"] == "pending" for a in w["approvals"]):
                break
            await asyncio.sleep(0.03)
        await approver.ok("POST", f"/approvals/{pending(w)['id']}/approve", json={})
    w = await until(operator, workflow_id, "completed")
    assert w["outcome"] == "not_recovered"
    assert (await operator.ok("GET", f"/incidents/{w['incident_id']}"))["status"] == "escalated"


async def test_an_agent_cannot_declare_recovery(scripted):
    _, script, operator, approver = scripted

    def restart_only(plan, request):
        plan.actions[0].tool_name = "restart_service"
        plan.actions[0].arguments = [a for a in plan.actions[0].arguments if a.name == "service"]
        return plan if not request.context["earlier_attempts"] else plan.model_copy(update={"actions": []})

    script.change["RemediationProposal"] = restart_only
    script.change["VerificationOpinion"] = lambda opinion, _: opinion.model_copy(update={"recovered": True})
    workflow_id = await begin(operator, "high-cpu")
    w = await until(operator, workflow_id, "waiting_approval")
    await approver.ok("POST", f"/approvals/{pending(w)['id']}/approve", json={})
    w = await until(operator, workflow_id, "completed", "waiting_approval")
    while w["status"] != "completed":
        await asyncio.sleep(0.03)
        w = await until(operator, workflow_id, "completed", "waiting_approval")
    assert w["outcome"] == "not_recovered"
    assert w["verification"]["agent_agrees"] is False


async def test_a_plan_with_an_unregistered_action_is_refused(scripted):
    _, script, operator, _ = scripted

    def shell(plan, _):
        plan.actions[0].tool_name = "run_shell"
        return plan

    script.change["RemediationProposal"] = shell
    workflow_id = await begin(operator)
    w = await until(operator, workflow_id, "completed")
    assert (w["outcome"], w["approvals"]) == ("no_action", [])
    assert script.calls.count("remediation_agent") == 2  # it had one chance to correct itself
    events = (await operator.ok("GET", f"/workflows/{workflow_id}/events?limit=1000"))["items"]
    assert any(e["type"] == "plan.refused" and "run_shell" in str(e["payload"]) for e in events)


async def test_weak_evidence_starts_a_second_round_then_gives_up_honestly(scripted, lab_app):
    _, script, operator, _ = scripted
    lab_app.state.lab.reset()
    incident = await operator.ok(
        "POST",
        "/incidents",
        json={
            "title": "Orders feel odd today",
            "description": "The orders-api behaves strangely for a few customers.",
            "service": "orders-api",
        },
    )
    workflow_id = (await operator.ok("POST", f"/incidents/{incident['id']}/investigate"))["workflow_id"]
    w = await until(operator, workflow_id, "completed")
    assert max(a["round"] for a in w["agents"] if a["agent"] == "log_agent") == 2
    assert w["outcome"] == "no_action"
    assert w["hypotheses"][0]["confidence"] <= 0.2


async def test_failing_tools_leave_a_consistent_workflow(scripted, monkeypatch):
    c, _, operator, approver = scripted

    async def down(*_: Any, **__: Any) -> Any:
        raise IntegrationError("Log store is down", transient=False, code="unreachable")

    monkeypatch.setattr(LabLogs, "search", down)
    monkeypatch.setattr(LabMetrics, "query", down)
    workflow_id = await begin(operator)
    w = await until(operator, workflow_id, "waiting_approval", "completed")
    failed = [t for t in w["tools"] if t["status"] == "failed"]
    assert failed and all(t["error_code"] == "unreachable" for t in failed)
    refs = {t["ref"] for t in failed}
    assert not [e for e in w["evidence"] if e["tool_ref"] in refs], "a failed call became evidence"
    async with c.db.session() as s:
        wid = uuid.UUID(workflow_id)
        assert (
            await s.scalar(
                select(func.count())
                .select_from(ToolExecution)
                .where(ToolExecution.workflow_id == wid, ToolExecution.status == "running")
            )
            == 0
        )
        assert await s.scalar(
            select(func.count())
            .select_from(InvestigationEvidence)
            .where(InvestigationEvidence.workflow_id == wid)
        ) == len(w["evidence"])
        assert (
            await s.scalar(
                select(func.count())
                .select_from(WorkflowCheckpoint)
                .where(WorkflowCheckpoint.workflow_id == wid)
            )
            > 5
        )
    if w["status"] == "waiting_approval":
        await operator.ok("POST", f"/workflows/{workflow_id}/cancel")


async def test_an_action_that_fails_is_reported_as_unknown_and_measured(scripted, monkeypatch):
    _, _, operator, approver = scripted

    async def lost(*_: Any, **__: Any) -> Any:
        raise IntegrationError("Connection lost", transient=True, code="unreachable")

    monkeypatch.setattr(LabInfrastructure, "rollback", lost)
    workflow_id = await begin(operator)
    w = await until(operator, workflow_id, "waiting_approval")
    await approver.ok("POST", f"/approvals/{pending(w)['id']}/approve", json={})
    w = await until(operator, workflow_id, "completed")
    action = next(t for t in w["tools"] if t["tool"] == "rollback_deployment")
    assert (action["status"], action["attempts"]) == ("unknown", 1)
    assert w["outcome"] == "execution_failed"
    assert w["verification"]["recovered"] is False


async def test_only_one_investigation_per_incident(start: Start, operator: Api):
    w = await start("http-500")
    error = await operator.fails(409, "POST", f"/incidents/{w['incident_id']}/investigate")
    assert error["code"] == "already_running"
    error = await operator.fails(409, "POST", "/demo/scenarios/high-cpu/start")
    assert error["code"] == "simulator_busy"


async def test_step_timeout_pauses(container: Container, lab_app):
    script = Script()
    script.hold["triage_agent"] = asyncio.Event()
    async with running(lab_app, llm=LLMRouter(script), node_timeout_seconds=1) as c:
        operator = await signed_in(c, "operator")
        workflow_id = await begin(operator)
        await c.engine.wait_idle(uuid.UUID(workflow_id))
        w = await operator.ok("GET", f"/workflows/{workflow_id}")
        assert w["status"] == "paused" and "triage" in w["status_reason"]
        await operator.ok("POST", f"/workflows/{workflow_id}/cancel")
