from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable
from functools import partial
from typing import Any

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import RetryPolicy, Send
from sqlalchemy import update
from sqlalchemy.exc import InterfaceError, OperationalError

from app.core.config import Settings
from app.database.session import Database
from app.models import Workflow
from app.orchestration.bug_nodes import BugNodes, BugState
from app.orchestration.nodes import WorkflowNodes
from app.orchestration.state import WorkflowState
from app.services.events import EventBus

INVESTIGATORS = ("log_agent", "infra_agent", "knowledge_agent")


class StepTimeoutError(Exception):
    pass


def after_plan(state: WorkflowState) -> list[Send]:
    return [
        Send(t["agent"], {**state, "objective": t["objective"], "findings": []})
        for t in state["plan"]["tasks"]
    ]


def after_root_cause(state: WorkflowState) -> str:
    return "plan" if state["needs_more_evidence"] else "remediation"


def after_remediation(state: WorkflowState) -> str:
    return "approval" if state["remediation"]["actions"] else "incident_update"


def after_approval(state: WorkflowState) -> str:
    return "baseline" if state["approval"] == "approved" else "incident_update"


def after_verify(max_attempts: int, state: WorkflowState) -> str:
    retry = state["outcome"] == "not_recovered" and state["attempt"] < max_attempts
    return "root_cause" if retry else "incident_update"


def step_adder(
    graph: StateGraph[Any], settings: Settings, db: Database, events: EventBus
) -> Callable[[str, Callable[[Any], Awaitable[Any]]], None]:
    """Every step of every graph gets the same time limit, progress events and database retry."""

    def step(name: str, fn: Callable[[Any], Awaitable[Any]]) -> None:
        async def run(state: Any) -> Any:
            workflow_id = uuid.UUID(state["workflow_id"])
            async with db.session() as s:
                await s.execute(update(Workflow).where(Workflow.id == workflow_id).values(current_node=name))
            await events.emit(workflow_id, "step.started", step=name)
            try:
                async with asyncio.timeout(settings.node_timeout_seconds) as limit:
                    result = await fn(state)
            except TimeoutError as exc:
                if limit.expired():
                    raise StepTimeoutError(
                        f"The step '{name}' took longer than {settings.node_timeout_seconds:g} seconds"
                    ) from exc
                raise
            await events.emit(workflow_id, "step.finished", step=name)
            return result

        # Model and tool failures have their own retry rules. This one covers a dropped database connection.
        policy = RetryPolicy(
            max_attempts=3, initial_interval=0.5, retry_on=(OperationalError, InterfaceError)
        )
        graph.add_node(name, run, retry_policy=policy)

    return step


def build_graph(
    nodes: WorkflowNodes,
    settings: Settings,
    db: Database,
    events: EventBus,
    checkpointer: BaseCheckpointSaver[Any],
) -> CompiledStateGraph[Any, Any, Any, Any]:
    graph = StateGraph(WorkflowState)

    step = step_adder(graph, settings, db, events)
    step("intake", nodes.intake)
    step("triage", nodes.triage)
    step("plan", nodes.plan)
    for name in INVESTIGATORS:
        step(name, partial(nodes.investigate, name))
    step("aggregate", nodes.aggregate)
    step("root_cause", nodes.root_cause)
    step("remediation", nodes.remediation)
    step("approval", nodes.approval)
    step("baseline", nodes.baseline)
    step("execute", nodes.execute)
    step("verify", nodes.verify)
    step("incident_update", nodes.incident_update)
    step("report", nodes.report)

    graph.add_edge(START, "intake")
    graph.add_edge("intake", "triage")
    graph.add_edge("triage", "plan")
    graph.add_conditional_edges("plan", after_plan, list(INVESTIGATORS))
    for name in INVESTIGATORS:
        graph.add_edge(name, "aggregate")
    graph.add_edge("aggregate", "root_cause")
    graph.add_conditional_edges("root_cause", after_root_cause, ["plan", "remediation"])
    graph.add_conditional_edges("remediation", after_remediation, ["approval", "incident_update"])
    graph.add_conditional_edges("approval", after_approval, ["baseline", "incident_update"])
    graph.add_edge("baseline", "execute")
    graph.add_edge("execute", "verify")
    graph.add_conditional_edges(
        "verify", partial(after_verify, settings.max_remediation_attempts), ["root_cause", "incident_update"]
    )
    graph.add_edge("incident_update", "report")
    graph.add_edge("report", END)
    return graph.compile(checkpointer=checkpointer, name="incident-response")


def after_reproduce(max_attempts: int, state: BugState) -> str:
    """Two tests that pass are enough to believe that the code is fine. A broken test may be tried more often."""
    if state.get("outcome"):
        return "finish"
    if state["reproduction"]["verdict"] == "reproduced":
        return "propose_fix"
    if state["reproduction"]["passed_attempts"] >= 2:
        return "finish"
    return "write_test" if state["test_attempt"] < max_attempts else "finish"


def after_check_fix(max_attempts: int, state: BugState) -> str:
    if state["fix"]["ok"]:
        return "request_approval"
    again = state["fix_attempt"] < max_attempts and not state["fix"]["gave_up"]
    return "propose_fix" if again else "finish"


def build_bug_graph(
    nodes: BugNodes,
    settings: Settings,
    db: Database,
    events: EventBus,
    checkpointer: BaseCheckpointSaver[Any],
) -> CompiledStateGraph[Any, Any, Any, Any]:
    graph = StateGraph(BugState)
    step = step_adder(graph, settings, db, events)
    step("load_code", nodes.load_code)
    step("existing_tests", nodes.existing_tests)
    step("write_test", nodes.write_test)
    step("reproduce", nodes.reproduce)
    step("propose_fix", nodes.propose_fix)
    step("check_fix", nodes.check_fix)
    step("request_approval", nodes.request_approval)
    step("approval", nodes.approval)
    step("deliver", nodes.deliver)
    step("finish", nodes.finish)

    ended = lambda state, following: "finish" if state.get("outcome") else following
    graph.add_edge(START, "load_code")
    graph.add_conditional_edges(
        "load_code", lambda s: ended(s, "existing_tests"), ["existing_tests", "finish"]
    )
    graph.add_conditional_edges("existing_tests", lambda s: ended(s, "write_test"), ["write_test", "finish"])
    graph.add_conditional_edges("write_test", lambda s: ended(s, "reproduce"), ["reproduce", "finish"])
    graph.add_conditional_edges(
        "reproduce",
        partial(after_reproduce, settings.max_reproduction_attempts),
        ["write_test", "propose_fix", "finish"],
    )
    graph.add_edge("propose_fix", "check_fix")
    graph.add_conditional_edges(
        "check_fix",
        partial(after_check_fix, settings.max_fix_attempts),
        ["propose_fix", "request_approval", "finish"],
    )
    graph.add_edge("request_approval", "approval")
    graph.add_conditional_edges("approval", lambda s: ended(s, "deliver"), ["deliver", "finish"])
    graph.add_edge("deliver", "finish")
    graph.add_edge("finish", END)
    return graph.compile(checkpointer=checkpointer, name="bug-reproduction")
