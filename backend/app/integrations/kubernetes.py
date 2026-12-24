"""Kubernetes over its REST API. A service maps to the Deployment with the same name in one namespace."""

from __future__ import annotations

import ssl
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote

import httpx

from app.core.config import Settings
from app.core.errors import IntegrationError, NotConfiguredError
from app.integrations.base import (
    ActionResult,
    CheckResult,
    Container,
    ContainerList,
    Deployment,
    DeploymentHistory,
    InfrastructureAdapter,
    ServiceConfig,
    ServiceStatus,
)
from app.integrations.http import request_json
from app.models.enums import DataMode

_REVISION = "deployment.kubernetes.io/revision"
_MERGE = {"Content-Type": "application/strategic-merge-patch+json"}
_JSON_PATCH = {"Content-Type": "application/json-patch+json"}


class KubernetesInfrastructure(InfrastructureAdapter):
    name, mode = "kubernetes", DataMode.LIVE

    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None) -> None:
        if not (settings.kubernetes_api_url and settings.kubernetes_token):
            raise NotConfiguredError("Set KUBERNETES_API_URL and KUBERNETES_TOKEN to use Kubernetes")
        verify = (
            ssl.create_default_context(cafile=settings.kubernetes_ca_file)
            if settings.kubernetes_ca_file
            else True
        )
        self._ns = f"/namespaces/{quote(settings.kubernetes_namespace)}"
        self._http = httpx.AsyncClient(
            base_url=settings.kubernetes_api_url,
            timeout=20,
            verify=verify,
            transport=transport,
            headers={"Authorization": f"Bearer {settings.kubernetes_token.get_secret_value()}"},
        )

    async def _call(self, method: str, path: str, **kwargs: Any) -> Any:
        return await request_json(self._http, "Kubernetes", method, path, **kwargs)

    def _path(self, service: str) -> str:
        return f"/apis/apps/v1{self._ns}/deployments/{quote(service)}"

    async def _deployment(self, service: str) -> dict[str, Any]:
        return await self._call("GET", self._path(service))

    @staticmethod
    def _selector(deployment: dict[str, Any]) -> str:
        return ",".join(f"{k}={v}" for k, v in deployment["spec"]["selector"].get("matchLabels", {}).items())

    async def _replica_sets(self, deployment: dict[str, Any]) -> list[dict[str, Any]]:
        data = await self._call(
            "GET",
            f"/apis/apps/v1{self._ns}/replicasets",
            params={"labelSelector": self._selector(deployment)},
        )
        uid = deployment["metadata"]["uid"]
        owned = [
            r for r in data["items"] if any(o["uid"] == uid for o in r["metadata"].get("ownerReferences", []))
        ]
        return sorted(owned, key=lambda r: int(r["metadata"]["annotations"][_REVISION]), reverse=True)

    @staticmethod
    def _image(template: dict[str, Any]) -> str:
        return template["spec"]["containers"][0]["image"].rsplit("/", 1)[-1]

    async def status(self, service: str) -> ServiceStatus:
        d = await self._deployment(service)
        ready, wanted = d["status"].get("readyReplicas", 0), d["spec"].get("replicas", 1)
        return ServiceStatus(
            service=service,
            state="healthy" if ready >= wanted else "degraded" if ready else "critical",
            version=self._image(d["spec"]["template"]),
            replicas_ready=ready,
            replicas_desired=wanted,
            started_at=d["metadata"]["creationTimestamp"],
        )

    async def deployments(self, service: str) -> DeploymentHistory:
        d = await self._deployment(service)
        return DeploymentHistory(
            service=service,
            current_version=self._image(d["spec"]["template"]),
            history=[
                Deployment(
                    version=self._image(r["spec"]["template"]),
                    deployed_at=r["metadata"]["creationTimestamp"],
                    summary=f"revision {r['metadata']['annotations'][_REVISION]}",
                )
                for r in await self._replica_sets(d)
            ],
        )

    async def config(self, service: str) -> ServiceConfig:
        d = await self._deployment(service)
        env = d["spec"]["template"]["spec"]["containers"][0].get("env", [])
        return ServiceConfig(
            service=service, values={e["name"]: e.get("value", "[from a reference]") for e in env}
        )

    async def containers(self, service: str) -> ContainerList:
        d = await self._deployment(service)
        pods = await self._call("GET", f"/api/v1{self._ns}/pods", params={"labelSelector": self._selector(d)})
        out = []
        for pod in pods["items"]:
            for c in pod["status"].get("containerStatuses", []):
                state = next(iter(c["state"]), "unknown")
                out.append(
                    Container(
                        name=f"{pod['metadata']['name']}/{c['name']}",
                        restarts=c["restartCount"],
                        state=c["state"][state].get("reason", state) if state != "unknown" else state,
                        started_at=c["state"].get("running", {}).get("startedAt"),
                    )
                )
        return ContainerList(service=service, containers=out)

    @staticmethod
    def _result(action: str, service: str, detail: str, **values: Any) -> ActionResult:
        return ActionResult(
            action=action, service=service, detail=detail, applied_at=datetime.now(UTC).isoformat(), **values
        )

    async def restart(self, service: str, actor: str) -> ActionResult:
        note = {"opspilot/restarted-at": datetime.now(UTC).isoformat()}
        patch = {"spec": {"template": {"metadata": {"annotations": note}}}}
        await self._call("PATCH", self._path(service), json=patch, headers=_MERGE)
        return self._result("restart_service", service, f"Rolling restart of {service} started")

    async def rollback(self, service: str, target_version: str, actor: str) -> ActionResult:
        d = await self._deployment(service)
        current = self._image(d["spec"]["template"])
        candidates = [
            r
            for r in (await self._replica_sets(d))[1:]
            if self._image(r["spec"]["template"]) == target_version
        ]
        if not candidates:
            raise IntegrationError(f"{service} has no matching earlier revision", code="no_previous_version")
        template = candidates[0]["spec"]["template"]
        template["metadata"].get("labels", {}).pop("pod-template-hash", None)
        patch = [{"op": "replace", "path": "/spec/template", "value": template}]
        await self._call("PATCH", self._path(service), json=patch, headers=_JSON_PATCH)
        after = self._image(template)
        return self._result(
            "rollback_deployment", service, f"Rolling {service} back to {after}", before=current, after=after
        )

    async def scale(self, service: str, replicas: int, actor: str) -> ActionResult:
        before = (await self._deployment(service))["spec"].get("replicas", 1)
        await self._call(
            "PATCH",
            f"{self._path(service)}/scale",
            json={"spec": {"replicas": replicas}},
            headers={"Content-Type": "application/merge-patch+json"},
        )
        return self._result(
            "scale_service", service, f"Scaling {service} to {replicas}", before=before, after=replicas
        )

    async def update_config(self, service: str, key: str, value: str, actor: str) -> ActionResult:
        d = await self._deployment(service)
        container = d["spec"]["template"]["spec"]["containers"][0]
        current = next((e for e in container.get("env", []) if e["name"] == key), None)
        if current is None or "value" not in current:
            raise IntegrationError(f"{service} has no plain setting named {key}", code="unknown_key")
        patch = {
            "spec": {
                "template": {
                    "spec": {
                        "containers": [{"name": container["name"], "env": [{"name": key, "value": value}]}]
                    }
                }
            }
        }
        await self._call("PATCH", self._path(service), json=patch, headers=_MERGE)
        return self._result(
            "update_service_config", service, f"Set {key} on {service}", before=current["value"], after=value
        )

    async def check(self) -> CheckResult:
        try:
            data = await self._call("GET", f"/apis/apps/v1{self._ns}/deployments", params={"limit": 1})
        except IntegrationError as exc:
            return CheckResult(ok=False, detail=exc.message)
        return CheckResult(ok=True, detail=f"Kubernetes answered ({data['kind']})")
