"""Adapters for the demo lab simulator. Everything they return is labelled simulated."""

from __future__ import annotations

from typing import Any
from urllib.parse import quote

import httpx

from app.core.config import Settings
from app.core.errors import IntegrationError
from app.integrations.base import (
    ActionResult,
    CheckResult,
    ContainerList,
    DeploymentHistory,
    HealthAdapter,
    HealthResult,
    InfrastructureAdapter,
    LogPage,
    LogsAdapter,
    MetricsAdapter,
    MetricSeries,
    ServiceConfig,
    ServiceStatus,
)
from app.integrations.http import request_json
from app.models.enums import DataMode


class LabClient:
    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.http = httpx.AsyncClient(
            base_url=settings.lab_url,
            timeout=15,
            transport=transport,
            headers={"Authorization": f"Bearer {settings.lab_token.get_secret_value()}"},
        )

    async def call(self, method: str, path: str, **kwargs: Any) -> Any:
        return await request_json(self.http, "Demo lab", method, path, **kwargs)

    async def check(self) -> CheckResult:
        try:
            services = await self.call("GET", "/services")
        except IntegrationError as exc:
            return CheckResult(ok=False, detail=exc.message)
        return CheckResult(ok=True, detail=f"Simulator is running {len(services['items'])} services")


class _LabAdapter:
    name = "lab"
    mode = DataMode.SIMULATED

    def __init__(self, client: LabClient) -> None:
        self._lab = client

    async def check(self) -> CheckResult:
        return await self._lab.check()


class LabLogs(_LabAdapter, LogsAdapter):
    async def search(self, service, level, contains, minutes, limit) -> LogPage:  # type: ignore[no-untyped-def]
        params = {
            "service": service,
            "level": level,
            "contains": contains,
            "minutes": minutes,
            "limit": limit,
        }
        data = await self._lab.call("GET", "/logs", params={k: v for k, v in params.items() if v is not None})
        return LogPage.model_validate(data)


class LabMetrics(_LabAdapter, MetricsAdapter):
    async def query(self, service: str, minutes: int) -> MetricSeries:
        return MetricSeries.model_validate(
            await self._lab.call("GET", f"/services/{quote(service)}/metrics", params={"minutes": minutes})
        )


class LabHealth(_LabAdapter, HealthAdapter):
    async def health(self, service: str, health_url: str | None) -> HealthResult:
        return HealthResult.model_validate(await self._lab.call("GET", f"/services/{quote(service)}/health"))


class LabInfrastructure(_LabAdapter, InfrastructureAdapter):
    async def _get(self, service: str, part: str = "") -> Any:
        return await self._lab.call("GET", f"/services/{quote(service)}{part}")

    async def _act(self, service: str, action: str, actor: str, **body: Any) -> ActionResult:
        data = await self._lab.call(
            "POST", f"/services/{quote(service)}/actions/{action}", json={"actor": actor, **body}
        )
        return ActionResult.model_validate(data)

    async def status(self, service: str) -> ServiceStatus:
        return ServiceStatus.model_validate(await self._get(service))

    async def deployments(self, service: str) -> DeploymentHistory:
        return DeploymentHistory.model_validate(await self._get(service, "/deployments"))

    async def config(self, service: str) -> ServiceConfig:
        return ServiceConfig.model_validate(await self._get(service, "/config"))

    async def containers(self, service: str) -> ContainerList:
        return ContainerList.model_validate(await self._get(service, "/containers"))

    async def restart(self, service: str, actor: str) -> ActionResult:
        return await self._act(service, "restart", actor)

    async def rollback(self, service: str, target_version: str, actor: str) -> ActionResult:
        return await self._act(service, "rollback", actor, target_version=target_version)

    async def scale(self, service: str, replicas: int, actor: str) -> ActionResult:
        return await self._act(service, "scale", actor, replicas=replicas)

    async def update_config(self, service: str, key: str, value: str, actor: str) -> ActionResult:
        return await self._act(service, "config", actor, key=key, value=value)
