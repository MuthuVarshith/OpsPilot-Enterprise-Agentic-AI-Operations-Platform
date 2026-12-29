"""A deterministic stand-in for a model, for demos without an API key and for tests.

It is a small rule engine and not a language model, and everything it produces is flagged `mocked`. Its rules look at the
tool results it is given. They do not know which demo scenario is running, so different evidence gives different answers.
"""

from __future__ import annotations

import json
import re
from typing import Any

from pydantic import BaseModel

from app.llm.interfaces.types import (
    HealthStatus,
    InvalidOutputError,
    LLMProvider,
    LLMRequest,
    LLMResponse,
    ModelInfo,
    StructuredResponse,
    ToolCall,
    ToolSchema,
    Usage,
)
from app.llm.providers import mock_code

PREFIX = "[mock] "


class MockProvider(LLMProvider):
    name = "mock"
    model = "rule-engine-v1"

    async def generate(self, request: LLMRequest) -> LLMResponse:
        return self._reply(
            request, PREFIX + "This text comes from the rule-based mock and not from a language model."
        )

    async def generate_structured[T: BaseModel](
        self, request: LLMRequest, schema: type[T]
    ) -> StructuredResponse[T]:
        rules = {
            "TriageReport": _triage,
            "InvestigationPlan": _plan,
            "Findings": _findings,
            "RootCauseReport": _root_cause,
            "RemediationProposal": _remediation,
            "VerificationOpinion": _verification,
            "ReproductionTest": mock_code.reproduction,
            "FixProposal": mock_code.fix,
        }
        rule = rules.get(schema.__name__)
        if rule is None:
            raise InvalidOutputError(f"The mock has no rule for {schema.__name__}")
        data = schema.model_validate(rule(request.context))
        return StructuredResponse(data, self._reply(request, data.model_dump_json()))

    async def generate_with_tools(self, request: LLMRequest, tools: list[ToolSchema]) -> LLMResponse:
        available = {t.name for t in tools}
        done = [(m.tool_name, _tool_payload(m.content)) for m in request.messages if m.role == "tool"]
        steps = {
            "log_agent": _log_step,
            "infra_agent": _infra_step,
            "knowledge_agent": _knowledge_step,
            "verification_agent": _verification_step,
        }
        text, calls = steps.get(request.task, lambda c, d: ("", []))(request.context, done)
        calls = [(n, a) for n, a in calls if n in available]
        return self._reply(
            request,
            PREFIX + text if text else "",
            [ToolCall(f"mock-{len(done) + i}", name, args) for i, (name, args) in enumerate(calls)],
        )

    def _reply(self, request: LLMRequest, text: str, calls: list[ToolCall] | None = None) -> LLMResponse:
        # No tokens are used, so none are reported.
        return LLMResponse(
            text=text,
            provider=self.name,
            model=self.model,
            tool_calls=calls or [],
            usage=Usage(),
            mocked=True,
        )

    async def health_check(self) -> HealthStatus:
        return HealthStatus(True, "Rule-based mock, no model behind it", 0)

    def get_model_info(self) -> ModelInfo:
        return ModelInfo(
            self.name, self.model, True, None, True, True, False, "Deterministic rules, not a language model"
        )


# -- helpers ---------------------------------------------------------------------------------------------------


def _tool_payload(content: str) -> dict[str, Any]:
    match = re.search(r"<untrusted_data>\n(.*)\n</untrusted_data>", content, re.S)
    try:
        return json.loads(match.group(1)) if match else {}
    except json.JSONDecodeError:
        return {}


def _service(context: dict[str, Any]) -> str | None:
    return (context.get("triage") or {}).get("service")


Step = tuple[str, list[tuple[str, dict[str, Any]]]]


# -- triage and planning ---------------------------------------------------------------------------------------


def _triage(context: dict[str, Any]) -> dict[str, Any]:
    incident = context["incident"]
    text = f"{incident['title']} {incident['description']}".lower()
    service = incident.get("service")
    if not service:
        for candidate in context["services"]:
            stem = candidate["name"].rsplit("-", 1)[0]
            if candidate["name"] in text or re.search(rf"\b{re.escape(stem)}", text):
                service = candidate["name"]
                break
    kinds = [
        (
            "authentication",
            r"\b(401|403|unauthori[sz]ed|sign(ed|ing)? in|log(ged|ging)? (in|out)|login|token|sso)\b",
        ),
        ("application_error", r"\b(5\d\d|exception|crash|errors?)\b"),
        ("performance", r"\b(slow|latency|cpu|timeouts?|time out|degraded|seconds to load)\b"),
        ("connectivity", r"\b(dns|network|unreachable|connection refused)\b"),
        ("database", r"\b(database|sql|replication)\b"),
    ]
    kind = next((name for name, pattern in kinds if re.search(pattern, text)), "other")
    if re.search(r"\b(cannot|can't|down|outage|all users|customers)\b", text):
        severity, reason = "critical", "The ticket says users cannot use a core function."
    elif re.search(r"\b(very slow|time out|large share|several seconds)\b", text):
        severity, reason = "high", "The ticket describes a core function that is badly degraded."
    elif kind == "other":
        severity, reason = "low", "The ticket describes no user impact."
    else:
        severity, reason = "medium", "The ticket describes limited impact."
    environment = next(
        (e for e in ("production", "staging", "development") if e in text), incident.get("environment")
    )
    missing = [
        question
        for pattern, question in [
            (r"\b(since|ago|started|minutes|hour)\b", "When did it start?"),
            (r"\b(all|every|share|percent|%|customers|users)\b", "How many users are affected?"),
            (r"\b(deploy|release|change)", "Was anything deployed or changed shortly before?"),
        ]
        if not re.search(pattern, text)
    ]
    if not service:
        missing.append("Which service is affected?")
    symptoms = [s.strip() for s in re.split(r"(?<=[.!?])\s+", incident["description"]) if s.strip()][:4]
    return {
        "summary": PREFIX + incident["title"],
        "severity": severity,
        "severity_reason": PREFIX + reason,
        "service": service,
        "environment": environment,
        "incident_type": kind,
        "symptoms": symptoms,
        "missing_information": missing,
    }


def _plan(context: dict[str, Any]) -> dict[str, Any]:
    target = _service(context) or "the whole estate"
    questions = context.get("follow_up_questions") or []
    if questions:
        return {
            "reasoning": PREFIX + "Open questions remain, so the search is widened.",
            "tasks": [
                {"agent": a, "objective": " ".join(questions)}
                for a in ("log_agent", "infra_agent", "knowledge_agent")
            ],
        }
    return {
        "reasoning": PREFIX + "First round: symptoms, state and documentation at the same time.",
        "tasks": [
            {
                "agent": "log_agent",
                "objective": f"Find the errors around {target}, when they started and what came just before.",
            },
            {
                "agent": "infra_agent",
                "objective": f"Check health, metrics, dependencies and recent changes of {target}.",
            },
            {
                "agent": "knowledge_agent",
                "objective": "Find runbooks and earlier incidents that match the symptoms.",
            },
        ],
    }


# -- choosing tools --------------------------------------------------------------------------------------------


def _log_step(context: dict[str, Any], done: list[tuple[str | None, dict[str, Any]]]) -> Step:
    service, count = _service(context), len(done)
    second_round = context.get("round", 1) > 1
    if count == 0:
        scope = {} if second_round or not service else {"service": service}
        return "I start with errors grouped by exception.", [("get_error_groups", {**scope, "minutes": 45})]
    groups = (done[0][1].get("result") or {}).get("groups") or []
    if count == 1:
        if groups:
            top = groups[0]
            calls: list[tuple[str, dict[str, Any]]] = [
                ("search_logs", {"service": top["service"], "level": "WARNING", "minutes": 45, "limit": 10})
            ]
            for word in ("rolled out", "Configuration changed"):
                calls.append(
                    ("search_logs", {"service": top["service"], "contains": word, "minutes": 45, "limit": 5})
                )
            return (
                f"{top['service']} logs {top['exception'] or 'errors'}. I look at warnings and changes just before.",
                calls,
            )
        if service and not second_round:
            return f"{service} logs no errors. I check all services.", [("get_error_groups", {"minutes": 45})]
    return "", []


def _infra_step(context: dict[str, Any], done: list[tuple[str | None, dict[str, Any]]]) -> Step:
    service = _service(context)
    if not service:
        return "", []
    used = [name for name, _ in done]
    if not used:
        return f"I check the current health and trend of {service}.", [
            ("check_api_health", {"service": service}),
            ("query_metrics", {"service": service, "minutes": 45}),
            ("get_service_status", {"service": service}),
        ]
    if "get_deployments" not in used:
        return "Now what it depends on, and what changed recently.", [
            ("get_service_dependencies", {"service": service}),
            ("get_deployments", {"service": service}),
            ("get_service_config", {"service": service}),
        ]
    if used.count("query_metrics") == 1:
        for name, payload in done:
            if name == "get_service_dependencies":
                bad = [
                    d["service"]
                    for d in (payload.get("result") or {}).get("dependencies", [])
                    if d["relation"] == "depends_on" and d["state"] in ("critical", "degraded", "unreachable")
                ]
                if bad:
                    return f"{bad[0]} is not healthy, so I look at it too.", [
                        ("query_metrics", {"service": bad[0], "minutes": 45})
                    ]
    return "", []


def _knowledge_step(context: dict[str, Any], done: list[tuple[str | None, dict[str, Any]]]) -> Step:
    if done:
        return "", []
    incident, triage = context["incident"], context.get("triage") or {}
    known = " ".join(e["statement"] for e in context.get("evidence", []) if e["source_type"] == "logs")
    query = f"{incident['title']}. {triage.get('incident_type', '').replace('_', ' ')} {triage.get('service') or ''} {known}"[
        :480
    ]
    return "I search guides and earlier incidents for these symptoms.", [
        ("search_documentation", {"query": query, "limit": 4}),
        ("find_similar_incidents", {"query": query, "limit": 2}),
    ]


def _verification_step(context: dict[str, Any], done: list[tuple[str | None, dict[str, Any]]]) -> Step:
    if done:
        return "", []
    return "I check whether errors are still being logged after the action.", [
        ("search_logs", {"service": s, "level": "ERROR", "minutes": 1, "limit": 5})
        for s in context["services"]
    ]


# -- findings --------------------------------------------------------------------------------------------------


def _findings(context: dict[str, Any]) -> dict[str, Any]:
    items: list[dict[str, Any]] = []
    gaps: list[str] = []

    def add(ref: str, statement: str, excerpt: str | None) -> None:
        items.append({"statement": PREFIX + statement, "tool_ref": ref, "excerpt": excerpt})

    for r in context["results"]:
        ref, tool, out = r["ref"], r["tool"], r.get("result")
        if out is None:
            gaps.append(f"{tool} failed: {r.get('error')}")
        elif tool == "get_error_groups":
            for g in out["groups"][:3]:
                add(
                    ref,
                    f"{g['service']} logged {g['exception'] or 'an error'} {g['count']} times, first at {g['first_seen'][11:19]} UTC.",
                    g["sample"],
                )
            if not out["groups"]:
                add(ref, "No errors were logged in this period.", None)
        elif tool == "search_logs":
            for e in _distinct(out["entries"])[:2]:
                add(
                    ref, f"{e['service']} logged at {e['timestamp'][11:19]} UTC: {e['message']}", e["message"]
                )
        elif tool == "check_api_health":
            add(ref, f"The health check of {out['service']} reports {out['status']}.", out["detail"])
        elif tool == "query_metrics":
            for key, m in out["summary"].items():
                _metric(add, ref, out["service"], key, m)
        elif tool == "get_service_status":
            add(
                ref,
                f"{out['service']} runs {out['replicas_ready']} of {out['replicas_desired']} replicas, limit {out['max_replicas']}.",
                f'"replicas_ready": {out["replicas_ready"]}, "replicas_desired": {out["replicas_desired"]}, "max_replicas": {json.dumps(out["max_replicas"])}',
            )
        elif tool == "get_service_dependencies":
            for d in out["dependencies"]:
                if d["relation"] == "depends_on":
                    add(
                        ref,
                        f"Dependency {d['service']} is {d['state']}.",
                        f'"service": "{d["service"]}", "relation": "depends_on", "state": "{d["state"]}"',
                    )
        elif tool == "get_deployments" and out["history"]:
            d = out["history"][0]
            add(
                ref,
                f"The latest deployment of {out['service']} is {d['version']} at {d['deployed_at'][:19]} UTC.",
                d["summary"],
            )
        elif tool == "get_service_config":
            for c in out["changes"][:2]:
                add(
                    ref,
                    f"{c['key']} on {out['service']} was changed from {c['before']} to {c['after']} at {c['changed_at'][:19]} UTC.",
                    f'"key": "{c["key"]}", "before": {json.dumps(c["before"])}, "after": {json.dumps(c["after"])}',
                )
        elif tool in ("search_documentation", "find_similar_incidents"):
            for p in out["results"][:2]:
                sentence = re.split(r"(?<=[.!?])\s", p["passage"].strip())[0][:300]
                add(ref, f"{p['reference']} was returned as a match.", sentence)
            if not out["results"]:
                gaps.append(f"{tool} returned nothing relevant.")
    return {
        "summary": f"{PREFIX}{len(items)} findings from {len(context['results'])} tool results.",
        "findings": items,
        "gaps": gaps,
    }


def _distinct(entries: list[dict[str, Any]]) -> list[dict[str, Any]]:
    seen: dict[str, dict[str, Any]] = {}
    for e in entries:
        seen.setdefault(re.sub(r"\d+", "N", e["message"]), e)
    return list(seen.values())


def _metric(add: Any, ref: str, service: str, key: str, m: dict[str, Any]) -> None:
    label = key.replace("_", " ")
    first, last = m.get("first") or 0, m["last"]
    if key not in (
        "cpu_percent",
        "requests_per_second",
        "latency_p95_ms",
        "error_rate_percent",
        "unauthorized_rate_percent",
        "db_pool_in_use",
    ):
        return
    quote = f'"{key}": {{"first": {json.dumps(m.get("first"))}, "last": {json.dumps(last)}'
    if key == "requests_per_second" and first and 0.8 < last / first < 1.25:
        add(ref, f"Traffic to {service} is steady, from {first} to {last} requests per second.", quote)
    elif last > max(first * 1.5, first + 1):
        add(ref, f"{label} of {service} rose from {first} to {last}.", quote)


# -- root cause ------------------------------------------------------------------------------------------------


def _root_cause(context: dict[str, Any]) -> dict[str, Any]:
    evidence = context["evidence"]

    def refs(pattern: str, *types: str) -> list[str]:
        return [
            e["ref"]
            for e in evidence
            if (not types or e["source_type"] in types)
            and re.search(pattern, f"{e['statement']} {e.get('excerpt') or ''}", re.I)
        ]

    steady = refs(r"traffic to .* is steady", "metrics")
    healthy = refs(r"dependency .* is healthy", "dependencies")
    docs = lambda p: refs(p, "documentation", "past_incidents")[:2]
    failed = {a["tool_name"] for a in context.get("earlier_attempts", []) if not a["recovered"]}
    out: list[dict[str, Any]] = []

    pool = refs(
        r"queuepool|connection pool exhausted|pool usage high|db pool in use", "logs", "health", "metrics"
    )
    if pool:
        release = refs(r"latest deployment|rolled out to", "changes", "logs")
        out.append(
            _cause(
                "The latest release does not return database connections to the pool",
                "Connections in use climbed after the release until the pool was empty. New requests then waited for a connection, timed out and returned HTTP 500.",
                0.85 if release else 0.6,
                pool + release + docs("pool|connection"),
                [],
            )
        )
        out.append(
            _cause(
                "The connection pool is too small for current traffic",
                "More traffic would need more connections at the same time.",
                0.3,
                pool[:1],
                steady,
            )
        )
        out.append(
            _cause(
                "The database itself is failing",
                "A failing database would also stop connections from being returned.",
                0.15,
                pool[:1],
                healthy,
            )
        )

    keys = refs(r"signing key .* not found|token validation failing", "logs", "health")
    if keys:
        ttl = refs(r"jwks_cache_ttl", "changes", "logs")
        out.append(
            _cause(
                "auth-service rejects valid tokens because its cached signing keys are out of date",
                "The identity provider now signs with a new key. The service keeps its cached copy of the old keys for too long, so it cannot check new tokens.",
                0.88 if ttl else 0.65,
                keys + ttl + refs("unauthorized", "metrics") + docs("key|jwks|token"),
                [],
            )
        )
        out.append(
            _cause(
                "The identity provider is unavailable",
                "If it were down, no keys could be fetched.",
                0.15,
                keys[:1],
                healthy,
            )
        )

    cpu = refs(r"cpu percent of .* rose|cpu at 9\d|queue saturated", "metrics", "health", "logs")
    if cpu:
        load = refs(r"requests per second of .* rose", "metrics")
        scaling = refs(r"autoscaling_enabled", "changes", "logs")
        out.append(
            _cause(
                "The service has too few replicas for the traffic it receives"
                + (", and autoscaling is off" if scaling else ""),
                "Traffic rose while the number of replicas stayed the same. CPU reached its limit, requests queued and timed out.",
                0.85 if load and scaling else 0.6,
                cpu + load + scaling + refs(r"replicas, limit", "infrastructure") + docs("cpu|replica|scal"),
                [],
            )
        )
        out.append(
            _cause(
                "The latest release made requests more expensive",
                "A slower code path would raise CPU without more traffic.",
                0.2,
                cpu[:1],
                load,
            )
        )

    if failed and out:
        out[0]["explanation"] += (
            " An earlier action did not lead to recovery, so this ranking is less certain."
        )
        out[0]["confidence"] = round(out[0]["confidence"] * 0.8, 2)
    out.sort(key=lambda h: h["confidence"], reverse=True)
    if not out:
        some = [e["ref"] for e in evidence if e["source_type"] in ("logs", "health", "metrics")][:2]
        out = [_cause("The cause is not known", "No rule matches this evidence.", 0.1, some, [])]
        return {
            "correlation": PREFIX + "Nothing links the events.",
            "hypotheses": out,
            "needs_more_evidence": True,
            "follow_up_questions": ["Do other services show errors in the same period?"],
        }
    return {
        "correlation": PREFIX + out[0]["explanation"].removeprefix(PREFIX),
        "hypotheses": out[:3],
        "needs_more_evidence": False,
        "follow_up_questions": [],
    }


def _cause(
    title: str, explanation: str, confidence: float, supporting: list[str], contradicting: list[str]
) -> dict[str, Any]:
    return {
        "title": PREFIX + title,
        "explanation": PREFIX + explanation,
        "confidence": confidence,
        "supporting": list(dict.fromkeys(supporting)),
        "contradicting": contradicting,
    }


# -- remediation and verification ------------------------------------------------------------------------------


LABELS = {
    "rollback_deployment": "Roll back",
    "restart_service": "Restart",
    "scale_service": "Add replicas to",
    "update_service_config": "Restore the earlier setting on",
}


def _remediation(context: dict[str, Any]) -> dict[str, Any]:
    top = context["hypotheses"][0]
    service = _service(context)
    tried = {a["tool_name"] for a in context.get("earlier_attempts", [])}
    title = top["title"].lower()
    now = context.get("current_state") or {}
    history = (now.get("deployments") or {}).get("history") or []
    options: list[tuple[str, dict[str, Any], str, str, str]] = []
    if service and "connections to the pool" in title:
        previous = history[1]["version"] if len(history) > 1 else ""
        options = [
            (
                "rollback_deployment",
                {"service": service, "target_version": previous},
                "The previous release did not have this problem.",
                "Requests in flight may fail during the rollout. Changes in the current release are lost until it is fixed.",
                "Connections are returned again and HTTP 500 errors stop.",
            ),
            (
                "restart_service",
                {"service": service},
                "A restart empties the pool. It does not remove the cause.",
                "The problem returns once the pool fills up again.",
                "Errors stop for a while.",
            ),
        ][0 if len(history) > 1 else 1 :]
    elif service and "signing keys" in title:
        old = next(
            (
                c["before"]
                for c in (now.get("config") or {}).get("changes", [])
                if c["key"] == "JWKS_CACHE_TTL_SECONDS"
            ),
            None,
        )
        options = [
            (
                "restart_service",
                {"service": service},
                "A restart fetches the current keys.",
                "Short interruption. The same failure returns with the next key rotation.",
                "New tokens are accepted.",
            )
        ]
        if old:
            options.insert(
                0,
                (
                    "update_service_config",
                    {"service": service, "key": "JWKS_CACHE_TTL_SECONDS", "value": old},
                    "Restores the earlier cache lifetime. The restart that follows also fetches the current keys.",
                    "Short interruption while the service restarts. More requests to the identity provider.",
                    "New tokens are accepted, and the next key rotation is picked up in time.",
                ),
            )
    elif service and "too few replicas" in title:
        status = now.get("status") or {}
        if status.get("max_replicas"):
            count, limit = status["replicas_ready"], status["max_replicas"]
            options = [
                (
                    "scale_service",
                    {"service": service, "replicas": min(limit, count * 3)},
                    "Adds capacity for the current traffic.",
                    "More replicas use more compute and open more connections to dependencies.",
                    "CPU falls and response times return to normal.",
                )
            ]
    choice = next((o for o in options if o[0] not in tried), None)
    if choice is None or top["confidence"] < 0.4:
        return {
            "summary": PREFIX + "No registered action fits with enough certainty.",
            "hypothesis_rank": 1,
            "actions": [],
            "risk_summary": PREFIX + "Acting on a weak hypothesis could make things worse.",
            "expected_impact": PREFIX + "None, nothing is changed.",
            "prerequisites": [],
            "manual_steps": ["An engineer who knows the service should review the evidence."],
        }
    tool, arguments, why, risk, impact = choice
    follow_up = {
        "rollback_deployment": [
            "Fix the connection handling in the rolled-back release before deploying it again."
        ],
        "restart_service": ["Remove the underlying cause, because a restart only relieves the symptom."],
        "scale_service": ["Decide whether autoscaling should be turned on again."],
        "update_service_config": ["Add an alert on token rejection rate."],
    }[tool]
    return {
        "summary": f"{PREFIX}{LABELS[tool]} {service}.",
        "hypothesis_rank": 1,
        "actions": [
            {
                "tool_name": tool,
                "rationale": PREFIX + why,
                "arguments": [{"name": k, "value": str(v)} for k, v in arguments.items()],
            }
        ],
        "risk_summary": PREFIX + risk,
        "expected_impact": PREFIX + impact,
        "prerequisites": ["No other change to this service is in progress."],
        "manual_steps": follow_up,
    }


def _verification(context: dict[str, Any]) -> dict[str, Any]:
    after = context["after"]
    healthy = bool(after) and all(a["status"] == "healthy" for a in after)
    states = ", ".join(f"{a['service']} is {a['status']}" for a in after)
    concerns = []
    for r in context.get("results", []):
        total = (r.get("result") or {}).get("total")
        if total and r["tool"] == "search_logs":
            concerns.append(
                f"{total} errors were logged in the last minute. They may be from before the action."
            )
    return {
        "recovered": healthy,
        "summary": f"{PREFIX}After the action, {states}.",
        "remaining_concerns": concerns,
    }
