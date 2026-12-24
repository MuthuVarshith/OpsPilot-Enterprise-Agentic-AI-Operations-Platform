"""What must never happen: an action without a valid approval, by the wrong person, twice, or with other arguments."""

from __future__ import annotations

import asyncio
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import func, select, text, update
from sqlalchemy.exc import DBAPIError

from app.container import Container
from app.models import ApprovalRequest, AuditEvent, ToolExecution, User
from app.models.base import utcnow
from app.models.enums import DataMode, ExecutionStatus, Risk
from app.security.principal import Principal
from app.tools.base import NO_RETRY, RetryPolicy, ToolContext, ToolInput, ToolRegistry, ToolSpec
from app.tools.executor import ToolExecutor
from tests.conftest import PASSWORD, Api, Start, add_user, client_for, pending, until


async def principal(c: Container, who: str) -> Principal:
    async with c.db.session() as s:
        return Principal.of(
            (await s.scalars(select(User).where(User.email == f"{who}@opspilot.example"))).one()
        )


async def context(c: Container, who: str = "operator", workflow_id: str | None = None) -> ToolContext:
    return ToolContext(c.tool_deps, await principal(c, who), uuid.UUID(workflow_id) if workflow_id else None)


def actions_run(lab_app) -> list[dict]:
    return lab_app.state.lab.actions


@pytest.mark.parametrize(
    "tool", ["restart_service", "rollback_deployment", "scale_service", "update_service_config"]
)
async def test_sensitive_tools_never_run_without_approval(tool, container: Container, lab_app):
    arguments = {"service": "orders-api"} | {
        "rollback_deployment": {"target_version": "2.12.4"},
        "scale_service": {"replicas": 5},
        "update_service_config": {"key": "DB_POOL_SIZE", "value": "40"},
    }.get(tool, {})
    before = len(actions_run(lab_app))
    result = await container.executor.execute(tool, arguments, await context(container, "admin"))
    assert (result.ok, result.error_code) == (False, "approval_required")
    made_up = await container.executor.execute(
        tool, arguments, await context(container, "admin"), approval_id=uuid.uuid4()
    )
    assert (made_up.ok, made_up.error_code) == (False, "approval_required")
    assert len(actions_run(lab_app)) == before


async def test_pending_approval_is_not_enough_and_approval_covers_only_its_arguments(
    start: Start, container, approver: Api, lab_app
):
    w = await start("http-500")
    request = pending(w)
    ctx = await context(container, workflow_id=w["id"])
    run = lambda args: container.executor.execute(
        request["tool_name"], args, ctx, approval_id=uuid.UUID(request["id"])
    )
    before = len(actions_run(lab_app))
    assert (await run(request["arguments"])).error_code == "approval_required"
    async with (
        container.db.session() as s
    ):  # approve in the table only, so that the workflow does not continue
        await s.execute(
            update(ApprovalRequest)
            .where(ApprovalRequest.id == uuid.UUID(request["id"]))
            .values(expires_at=utcnow() + timedelta(hours=1))
        )
    await container.approvals.decide(
        await principal(container, "approver"), uuid.UUID(request["id"]), approve=True, comment=None
    )
    other = {**request["arguments"], "target_version": "2.12.4"}
    assert (await run(other)).error_code == "approval_mismatch"
    assert len(actions_run(lab_app)) == before


async def test_approval_works_only_once(
    start: Start, container: Container, approver: Api, operator: Api, lab_app
):
    w = await start("http-500")
    request = pending(w)
    await approver.ok("POST", f"/approvals/{request['id']}/approve", json={})
    await until(operator, w["id"], "completed")
    count = len(actions_run(lab_app))
    ctx = await context(container, workflow_id=w["id"])
    again = await container.executor.execute(
        request["tool_name"], request["arguments"], ctx, approval_id=uuid.UUID(request["id"])
    )
    assert again.ok  # the saved result is returned
    assert len(actions_run(lab_app)) == count  # and the action did not run again
    error = await approver.fails(409, "POST", f"/approvals/{request['id']}/approve", json={})
    assert "already" in error["message"]


async def test_requester_viewer_and_stranger_cannot_approve(
    start: Start, container, operator: Api, viewer: Api
):
    w = await start("http-500")
    path = f"/approvals/{pending(w)['id']}/approve"
    own = await operator.fails(403, "POST", path, json={})
    assert "someone else" in own["message"]
    await viewer.fails(403, "POST", path, json={})
    await client_for(container).fails(401, "POST", path, json={})
    listed = (await operator.ok("GET", "/approvals?status=pending"))["items"][0]
    assert "someone else" in listed["obstacle"]
    async with container.db.session() as s:
        denied = await s.scalar(
            select(func.count())
            .select_from(AuditEvent)
            .where(
                AuditEvent.action == "approval.decide",
                AuditEvent.outcome == "denied",
                AuditEvent.workflow_id == uuid.UUID(w["id"]),
            )
        )
    assert denied == 1


async def test_approval_dies_with_the_approvers_access(start: Start, container: Container, admin: Api):
    w = await start("http-500")
    request = pending(w)
    temp, user_id = await add_user(admin, container, "operator")
    async with container.db.session() as s:
        actor = Principal.of(await s.get_one(User, uuid.UUID(user_id)))
    await container.approvals.decide(actor, uuid.UUID(request["id"]), approve=True, comment=None)
    await admin.ok("PATCH", f"/users/{user_id}", json={"is_active": False})
    await temp.fails(401, "GET", "/auth/me")
    result = await container.executor.execute(
        request["tool_name"],
        request["arguments"],
        await context(container, workflow_id=w["id"]),
        approval_id=uuid.UUID(request["id"]),
    )
    assert result.error_code == "approver_not_authorised"


async def test_expired_approval_ends_the_workflow_without_action(
    start: Start, container: Container, approver: Api, operator: Api, lab_app
):
    w = await start("http-500")
    request = pending(w)
    before = len(actions_run(lab_app))
    async with container.db.session() as s:
        await s.execute(
            update(ApprovalRequest)
            .where(ApprovalRequest.id == uuid.UUID(request["id"]))
            .values(expires_at=utcnow())
        )
    error = await approver.fails(409, "POST", f"/approvals/{request['id']}/approve", json={})
    assert error["code"] == "approval_expired"
    await container.engine.sweep()
    w = await until(operator, w["id"], "completed")
    assert w["outcome"] == "expired"
    assert len(actions_run(lab_app)) == before
    assert (await operator.ok("GET", f"/incidents/{w['incident_id']}"))["status"] == "escalated"


async def test_rejection_ends_the_workflow_without_action(
    start: Start, approver: Api, operator: Api, lab_app
):
    w = await start("high-cpu")
    before = len(actions_run(lab_app))
    path = f"/approvals/{pending(w)['id']}/reject"
    await approver.fails(422, "POST", path, json={})  # a reason is required
    await approver.ok("POST", path, json={"comment": "Budget freeze"})
    w = await until(operator, w["id"], "completed")
    assert w["outcome"] == "rejected"
    assert len(actions_run(lab_app)) == before
    assert "Budget freeze" in (await operator.get(f"/workflows/{w['id']}/report")).text


async def test_two_people_deciding_at_once_leave_one_decision(
    start: Start, container: Container, approver: Api, admin: Api, operator: Api, lab_app
):
    w = await start("http-500")
    path = f"/approvals/{pending(w)['id']}/approve"
    before = len(actions_run(lab_app))
    replies = await asyncio.gather(
        *(c.request("POST", path, json={}) for c in (approver, admin, approver, admin))
    )
    assert sorted(r.status_code for r in replies) == [200, 409, 409, 409]
    await until(operator, w["id"], "completed")
    assert len(actions_run(lab_app)) == before + 1


# -- executor ------------------------------------------------------------------------------------------------------


async def test_unknown_tool_extra_arguments_and_foreign_tools_are_refused(container: Container):
    ctx = await context(container)
    run = container.executor.execute
    assert (await run("run_shell", {"command": "id"}, ctx)).error_code == "unknown_tool"
    assert (
        await run("search_logs", {"service": "orders-api", "sql": "DROP TABLE users"}, ctx)
    ).error_code == "invalid_arguments"
    assert (await run("search_logs", {"service": "../../etc"}, ctx)).error_code == "invalid_arguments"
    assert (
        await run("search_logs", {}, ctx, allowed=frozenset({"query_metrics"}))
    ).error_code == "tool_not_allowed"
    unknown = await run("query_metrics", {"service": "billing-api"}, ctx)
    assert unknown.error_code == "unknown_service"
    assert "orders-api" in (unknown.error or "")


async def test_permissions_are_checked_for_the_person_behind_the_agent(container: Container):
    incident = {"title": "Something is wrong", "description": "Longer description here"}
    result = await container.executor.execute("create_incident", incident, await context(container, "viewer"))
    assert result.error_code == "permission_denied"


async def test_retries_are_bounded_and_failures_are_recorded(container: Container):
    from app.core.errors import IntegrationError
    from app.integrations.base import CheckResult

    calls: dict[str, int] = {"flaky": 0, "broken": 0, "slow": 0, "crash": 0}

    async def flaky(ctx, a):
        calls["flaky"] += 1
        if calls["flaky"] < 3:
            raise IntegrationError("busy", transient=True)
        return CheckResult(ok=True, detail="password=hunter2 done")

    async def broken(ctx, a):
        calls["broken"] += 1
        raise IntegrationError("no", transient=False, code="refused")

    async def slow(ctx, a):
        calls["slow"] += 1
        await asyncio.sleep(5)

    async def crash(ctx, a):
        calls["crash"] += 1
        raise KeyError("secret detail")

    registry = ToolRegistry()
    for name, handler in (("flaky", flaky), ("broken", broken), ("slow", slow), ("crash", crash)):
        registry.register(
            ToolSpec(
                name,
                "t",
                "t",
                ToolInput,
                CheckResult,
                "tools:observe",
                Risk.READ_ONLY,
                handler,
                retry=RetryPolicy(3, 0.001),
                timeout_seconds=0.05 if name == "slow" else 5,
            )
        )
    executor = ToolExecutor(registry, container.db, container.events)
    ctx = await context(container)
    good = await executor.execute("flaky", {}, ctx)
    assert good.ok and good.mode is DataMode.LOCAL
    assert "hunter2" not in str(good.output)
    assert (await executor.execute("broken", {}, ctx)).error_code == "refused"
    assert (await executor.execute("slow", {}, ctx)).error_code == "timeout"
    crashed = await executor.execute("crash", {}, ctx)
    assert crashed.error_code == "internal_error" and "secret detail" not in (crashed.error or "")
    assert calls == {"flaky": 3, "broken": 1, "slow": 3, "crash": 1}
    async with container.db.session() as s:
        row = (await s.scalars(select(ToolExecution).where(ToolExecution.id == good.execution_id))).one()
        assert (row.attempts, row.status) == (3, ExecutionStatus.SUCCEEDED)


def test_sensitive_tools_cannot_be_registered_with_retries():
    with pytest.raises(ValueError, match="must not be retried"):
        ToolSpec("x", "t", "t", ToolInput, ToolInput, "p", Risk.SENSITIVE, None)  # type: ignore[arg-type]
    ToolSpec("x", "t", "t", ToolInput, ToolInput, "p", Risk.SENSITIVE, None, retry=NO_RETRY)  # type: ignore[arg-type]


async def test_audit_log_cannot_be_changed(container: Container):
    for statement in (
        "UPDATE audit_events SET action = 'x'",
        "DELETE FROM audit_events",
        "TRUNCATE audit_events",
    ):
        with pytest.raises(DBAPIError, match="append-only"):
            async with container.db.session() as s:
                await s.execute(text(statement))


async def test_every_service_action_has_an_audit_record(start: Start, approver: Api, operator: Api):
    w = await start("http-500")
    await approver.ok("POST", f"/approvals/{pending(w)['id']}/approve", json={"comment": "ok"})
    w = await until(operator, w["id"], "completed")
    items = (await operator.ok("GET", f"/audit-logs?workflow_id={w['id']}&limit=100"))["items"]
    actions = {i["action"] for i in items}
    assert {"workflow.start", "approval.request", "approval.approve", "tool.rollback_deployment"} <= actions
    assert sum(a["action"].startswith("tool.") for a in items) == len(w["tools"])
    assert PASSWORD not in str(items)
