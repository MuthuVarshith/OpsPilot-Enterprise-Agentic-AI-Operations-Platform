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
from app.orchestration.nodes import WorkflowNodes
from app.orchestration.state import WorkflowState
from app.services.events import EventBus

INVESTIGATORS = ("log_agent", "infra_agent", "knowledge_agent")
Node = Callable[[WorkflowState], Awaitable[WorkflowState]]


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


def build_graph(
    nodes: WorkflowNodes,
    settings: Settings,
    db: Database,
    events: EventBus,
    checkpointer: BaseCheckpointSaver[Any],
) -> CompiledStateGraph[Any, Any, Any, Any]:
    graph = StateGraph(WorkflowState)

    def step(name: str, fn: Node) -> None:
        async def run(state: WorkflowState) -> WorkflowState:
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
