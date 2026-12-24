"""Live adapters against recorded wire formats. The Loki and Prometheus adapters are also tried against real servers, see docs."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from typing import Any

import httpx
import pytest

from app.core.errors import IntegrationError, NotConfiguredError
from app.integrations.http_health import HttpHealth
from app.integrations.hub import IntegrationHub
from app.integrations.kubernetes import KubernetesInfrastructure
from app.integrations.loki import LokiLogs
from app.integrations.prometheus import PrometheusMetrics
from app.integrations.ticketing import JiraTicketing
from app.models.enums import DataMode
from tests.conftest import Api, make_settings


class Recorder:
    def __init__(self, routes: dict[tuple[str, str], Any]) -> None:
        self.routes, self.seen = routes, []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.seen.append(request)
        reply = self.routes.get((request.method, request.url.path))
        if reply is None:
            return httpx.Response(404, json={"message": f"no route for {request.method} {request.url.path}"})
        return reply if isinstance(reply, httpx.Response) else httpx.Response(200, json=reply)

    def bodies(self, method: str) -> list[Any]:
        return [json.loads(r.content) for r in self.seen if r.method == method]


JIRA = {
    "jira_base_url": "https://x.atlassian.net",
    "jira_email": "a@b.co",
    "jira_api_token": "t",
    "jira_project_key": "OPS",
}


async def test_jira_create_comment_and_transition():
    to = lambda i, key: {"id": i, "to": {"statusCategory": {"key": key}}}
    server = Recorder(
        {
            ("POST", "/rest/api/3/issue"): httpx.Response(201, json={"key": "OPS-7"}),
            ("POST", "/rest/api/3/issue/OPS-7/comment"): httpx.Response(201, json={}),
            ("GET", "/rest/api/3/issue/OPS-7/transitions"): {
                "transitions": [to("11", "indeterminate"), to("31", "done")]
            },
            ("POST", "/rest/api/3/issue/OPS-7/transitions"): httpx.Response(204),
        }
    )
    jira = JiraTicketing(make_settings(**JIRA), httpx.MockTransport(server))
    assert await jira.create("Title", "First\nSecond", "high") == "OPS-7"
    await jira.comment("OPS-7", "Hello")
    assert await jira.set_status("OPS-7", "resolved") is True
    assert await jira.set_status("OPS-7", "open") is False  # this site has no transition back to "new"
    created, comment, transition = server.bodies("POST")
    assert created["fields"]["project"] == {"key": "OPS"}
    assert len(created["fields"]["description"]["content"]) == 2
    assert comment["body"]["type"] == "doc"
    assert transition == {"transition": {"id": "31"}}
    assert server.seen[0].headers["authorization"].startswith("Basic ")


async def test_loki_query_parsing_and_escaping():
    now = str(int(datetime.now(UTC).timestamp() * 1e9))
    line = json.dumps({"message": "boom", "exception": "ValueError", "status": 500})
    server = Recorder(
        {
            ("GET", "/loki/api/v1/query_range"): {
                "data": {
                    "result": [
                        {
                            "stream": {"service": "orders-api", "level": "error"},
                            "values": [[now, line], [now, "plain text"]],
                        }
                    ]
                }
            },
            ("GET", "/loki/api/v1/query"): {"data": {"result": [{"value": [0, "41"]}]}},
        }
    )
    loki = LokiLogs(make_settings(loki_url="http://loki"), httpx.MockTransport(server))
    page = await loki.search("orders-api", "ERROR", '"} |= "x', 10, 5)
    assert page.total == 41
    assert {e.message for e in page.entries} == {"boom", "plain text"}
    assert page.entries[0].level == "ERROR"
    assert server.seen[0].url.params["query"] == '{service="orders-api", level="ERROR"} |= "\\"} |= \\"x"'


async def test_prometheus_series_and_missing_data():
    result = {"data": {"result": [{"values": [[1000, "1"], [1060, "3"], [1120, "NaN"]]}]}}
    prom = PrometheusMetrics(
        make_settings(prometheus_url="http://prom"),
        httpx.MockTransport(Recorder({("GET", "/api/v1/query_range"): result})),
    )
    series = await prom.query("orders-api", 30)
    cpu = series.summary["cpu_percent"]
    assert (cpu.first, cpu.last, cpu.max, cpu.avg) == (1, 3, 3, 2)
    assert len(series.points) == 2
    empty = Recorder({("GET", "/api/v1/query_range"): {"data": {"result": []}}})
    with pytest.raises(IntegrationError, match="no metrics"):
        await PrometheusMetrics(
            make_settings(prometheus_url="http://prom"), httpx.MockTransport(empty)
        ).query("x", 30)


def k8s_objects() -> dict[tuple[str, str], Any]:
    def template(image: str, hash_: str | None = None) -> dict[str, Any]:
        labels = {"app": "orders"} | ({"pod-template-hash": hash_} if hash_ else {})
        return {
            "metadata": {"labels": labels},
            "spec": {
                "containers": [
                    {
                        "name": "app",
                        "image": f"registry.example/orders:{image}",
                        "env": [
                            {"name": "POOL", "value": "30"},
                            {"name": "SECRET", "valueFrom": {"secretKeyRef": {}}},
                        ],
                    }
                ]
            },
        }

    def replica_set(revision: int, image: str, owner: str = "u1") -> dict[str, Any]:
        return {
            "metadata": {
                "annotations": {"deployment.kubernetes.io/revision": str(revision)},
                "creationTimestamp": f"2026-01-0{revision}T00:00:00Z",
                "ownerReferences": [{"uid": owner}],
            },
            "spec": {"template": template(image, f"h{revision}")},
        }

    deployment = {
        "metadata": {"uid": "u1", "creationTimestamp": "2026-01-01T00:00:00Z"},
        "status": {"readyReplicas": 2},
        "spec": {"replicas": 3, "selector": {"matchLabels": {"app": "orders"}}, "template": template("2.0")},
    }
    base = "/apis/apps/v1/namespaces/default"
    return {
        ("GET", f"{base}/deployments/orders-api"): deployment,
        ("GET", f"{base}/replicasets"): {
            "items": [
                replica_set(1, "1.0"),
                replica_set(3, "2.0"),
                replica_set(2, "1.1"),
                replica_set(9, "9.9", "other"),
            ]
        },
        ("PATCH", f"{base}/deployments/orders-api"): {},
        ("PATCH", f"{base}/deployments/orders-api/scale"): {},
    }


async def test_kubernetes_reads_and_actions():
    server = Recorder(k8s_objects())
    k8s = KubernetesInfrastructure(
        make_settings(kubernetes_api_url="https://k8s", kubernetes_token="t"), httpx.MockTransport(server)
    )
    status = await k8s.status("orders-api")
    assert (status.state, status.version, status.replicas_ready) == ("degraded", "orders:2.0", 2)
    assert [d.version for d in (await k8s.deployments("orders-api")).history] == [
        "orders:2.0",
        "orders:1.1",
        "orders:1.0",
    ]
    assert (await k8s.config("orders-api")).values == {"POOL": "30", "SECRET": "[from a reference]"}

    done = await k8s.rollback("orders-api", "orders:1.1", "me")
    assert (done.before, done.after) == ("orders:2.0", "orders:1.1")
    patch = server.bodies("PATCH")[-1]
    assert patch[0]["path"] == "/spec/template"
    assert "pod-template-hash" not in patch[0]["value"]["metadata"]["labels"]
    with pytest.raises(IntegrationError, match="no matching"):
        await k8s.rollback("orders-api", "orders:7.7", "me")
    assert (await k8s.scale("orders-api", 5, "me")).before == 3
    with pytest.raises(IntegrationError, match="no plain setting"):
        await k8s.update_config("orders-api", "SECRET", "x", "me")
    await k8s.restart("orders-api", "me")
    assert "restarted-at" in json.dumps(server.bodies("PATCH")[-1])


async def test_http_health():
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.host == "gone":
            raise httpx.ConnectError("refused")
        return httpx.Response(503 if request.url.host == "bad" else 200, text="body")

    health = HttpHealth(httpx.MockTransport(handler))
    assert (await health.health("a", "http://good/")).status == "healthy"
    assert (await health.health("a", "http://bad/")).status == "critical"
    assert (await health.health("a", "http://gone/")).status == "unreachable"
    with pytest.raises(NotConfiguredError):
        await health.health("a", None)


def test_live_adapters_without_settings_fail_instead_of_simulating():
    hub = IntegrationHub(make_settings())
    for capability, adapter in (
        ("ticketing", "jira"),
        ("logs", "loki"),
        ("metrics", "prometheus"),
        ("infrastructure", "kubernetes"),
    ):
        assert hub.option(capability, adapter).mode is DataMode.LIVE
        assert hub.missing_settings(capability, adapter)
        with pytest.raises(NotConfiguredError):
            hub.adapter(capability, adapter)


async def test_integration_api(admin: Api, operator: Api):
    items = {i["capability"]: i for i in (await operator.ok("GET", "/integrations"))["items"]}
    assert items["logs"]["adapter"] == "lab"
    await operator.fails(403, "PATCH", "/integrations/logs", json={"adapter": "loki"})
    error = await admin.fails(409, "PATCH", "/integrations/logs", json={"adapter": "loki"})
    assert "LOKI_URL" in error["message"]
    await admin.fails(422, "PATCH", "/integrations/logs", json={"adapter": "splunk"})
    assert (await admin.ok("POST", "/integrations/logs/test"))["ok"] is True
    await admin.ok("PATCH", "/integrations/logs", json={"adapter": "lab"})
