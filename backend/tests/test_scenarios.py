"""The demo scenarios from ticket to report, through the public API, with approvals by a second person."""

from __future__ import annotations

import pytest

from tests.conftest import Api, Start, pending, until

CASES = [
    (
        "http-500",
        "orders-api",
        "critical",
        "application_error",
        "rollback_deployment",
        {"service": "orders-api", "target_version": "2.13.1"},
    ),
    (
        "auth-failure",
        "auth-service",
        None,
        "authentication",
        "update_service_config",
        {"service": "auth-service", "key": "JWKS_CACHE_TTL_SECONDS", "value": "300"},
    ),
    (
        "high-cpu",
        "catalog-api",
        "high",
        "performance",
        "scale_service",
        {"service": "catalog-api", "replicas": 9},
    ),
]


@pytest.mark.parametrize(("scenario", "service", "severity", "kind", "tool", "arguments"), CASES)
async def test_scenario_is_resolved(
    scenario, service, severity, kind, tool, arguments, start: Start, operator: Api, approver: Api
):
    w = await start(scenario)

    assert w["triage"]["service"] == service
    assert w["triage"]["incident_type"] == kind
    if severity:
        assert w["triage"]["severity"] == severity
    ran = {a["agent"] for a in w["agents"]}
    assert ran >= {
        "triage_agent",
        "log_agent",
        "infra_agent",
        "knowledge_agent",
        "root_cause_agent",
        "remediation_agent",
    }
    assert all(a["mocked"] for a in w["agents"])

    evidence = {e["ref"]: e for e in w["evidence"]}
    top = w["hypotheses"][0]
    assert top["supports"], "the leading cause cites no evidence"
    assert set(top["supports"] + top["contradicts"]) <= set(evidence)
    assert {evidence[r]["source_type"] for r in top["supports"]} >= {"logs", "changes"}
    assert any(e["source_type"] == "documentation" for e in evidence.values())

    request = pending(w)
    assert (request["tool_name"], request["arguments"]) == (tool, arguments)
    incident = await operator.ok("GET", f"/incidents/{w['incident_id']}")
    assert incident["status"] == "awaiting_approval"

    await approver.ok("POST", f"/approvals/{request['id']}/approve", json={})
    w = await until(operator, w["id"], "completed")

    assert w["outcome"] == "resolved"
    before, after = w["verification"]["before"][0], w["verification"]["after"][0]
    assert before["status"] != "healthy"
    assert after["status"] == "healthy"
    assert w["hypotheses"][0]["status"] == "confirmed"
    action = next(t for t in w["tools"] if t["tool"] == tool)
    assert (action["status"], action["mode"], action["approval_request_id"]) == (
        "succeeded",
        "simulated",
        request["id"],
    )
    incident = await operator.ok("GET", f"/incidents/{w['incident_id']}")
    assert incident["status"] == "resolved"
    assert incident["resolved_at"]

    report = (await operator.get(f"/workflows/{w['id']}/report")).text
    for heading in ("Mock AI", "Simulated environment", "## Facts", "## Hypotheses", "## Confirmed outcome"):
        assert heading in report


async def test_the_injected_fault_is_not_leaked_to_the_agents(start: Start, operator: Api):
    w = await start("http-500")
    incident = await operator.ok("GET", f"/incidents/{w['incident_id']}")
    assert "leak" not in (incident["title"] + incident["description"]).lower()


async def test_events_tell_the_whole_story_in_order(start: Start, operator: Api):
    w = await start("high-cpu")
    events = (await operator.ok("GET", f"/workflows/{w['id']}/events?limit=1000"))["items"]
    steps = [e["payload"]["step"] for e in events if e["type"] == "step.started"]
    assert steps[:3] == ["intake", "triage", "plan"]
    assert set(steps[3:6]) == {"log_agent", "infra_agent", "knowledge_agent"}
    assert steps[6:] == ["aggregate", "root_cause", "remediation", "approval"]
    # The three investigators overlap: all of them start before the first one ends.
    starts = [i for i, e in enumerate(events) if e["type"] == "agent.started" and e["agent"] in steps[3:6]]
    ends = [i for i, e in enumerate(events) if e["type"] == "agent.finished" and e["agent"] in steps[3:6]]
    assert max(starts) < min(ends)
    checkpoints = (await operator.ok("GET", f"/workflows/{w['id']}/checkpoints"))["items"]
    assert len(checkpoints) >= 8
