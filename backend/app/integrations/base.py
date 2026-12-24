"""One interface per capability. A tool talks to the interface and never knows which system answered."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import DataMode


class LogEntry(BaseModel):
    model_config = ConfigDict(extra="ignore")
    timestamp: str
    service: str
    level: str
    message: str
    instance: str | None = None
    version: str | None = None
    exception: str | None = None
    path: str | None = None
    status: int | None = None


class LogPage(BaseModel):
    total: int
    entries: list[LogEntry]


class MetricSummary(BaseModel):
    first: float | None = None
    last: float
    min: float
    max: float
    avg: float


class MetricSeries(BaseModel):
    service: str
    summary: dict[str, MetricSummary]
    points: list[dict[str, Any]]


class HealthResult(BaseModel):
    service: str
    status: str = Field(description="healthy, degraded, critical or unreachable")
    http_status: int | None = None
    latency_ms: float | None = None
    detail: str
    dependencies: dict[str, str] = Field(default_factory=dict)
    checked_at: str


class ServiceStatus(BaseModel):
    service: str
    state: str
    version: str | None = None
    replicas_ready: int
    replicas_desired: int
    max_replicas: int | None = None
    restarts: int = 0
    started_at: str | None = None


class Deployment(BaseModel):
    version: str
    deployed_at: str
    author: str | None = None
    summary: str | None = None


class DeploymentHistory(BaseModel):
    service: str
    current_version: str
    history: list[Deployment]


class ConfigChange(BaseModel):
    key: str
    before: Any
    after: Any
    author: str | None = None
    reason: str | None = None
    changed_at: str


class ServiceConfig(BaseModel):
    service: str
    values: dict[str, Any]
    changes: list[ConfigChange] = Field(default_factory=list)


class Container(BaseModel):
    name: str
    state: str
    restarts: int = 0
    started_at: str | None = None
    cpu_percent: float | None = None
    memory_percent: float | None = None


class ContainerList(BaseModel):
    service: str
    containers: list[Container]


class ActionResult(BaseModel):
    action: str
    service: str
    detail: str
    applied_at: str
    before: Any = None
    after: Any = None


class CheckResult(BaseModel):
    ok: bool
    detail: str


class Adapter(ABC):
    name: str
    mode: DataMode

    @abstractmethod
    async def check(self) -> CheckResult: ...


class LogsAdapter(Adapter):
    @abstractmethod
    async def search(
        self, service: str | None, level: str | None, contains: str | None, minutes: int, limit: int
    ) -> LogPage: ...


class MetricsAdapter(Adapter):
    @abstractmethod
    async def query(self, service: str, minutes: int) -> MetricSeries: ...


class HealthAdapter(Adapter):
    @abstractmethod
    async def health(self, service: str, health_url: str | None) -> HealthResult: ...


class InfrastructureAdapter(Adapter):
    @abstractmethod
    async def status(self, service: str) -> ServiceStatus: ...

    @abstractmethod
    async def deployments(self, service: str) -> DeploymentHistory: ...

    @abstractmethod
    async def config(self, service: str) -> ServiceConfig: ...

    @abstractmethod
    async def containers(self, service: str) -> ContainerList: ...

    @abstractmethod
    async def restart(self, service: str, actor: str) -> ActionResult: ...

    @abstractmethod
    async def rollback(self, service: str, target_version: str | None, actor: str) -> ActionResult: ...

    @abstractmethod
    async def scale(self, service: str, replicas: int, actor: str) -> ActionResult: ...

    @abstractmethod
    async def update_config(self, service: str, key: str, value: str, actor: str) -> ActionResult: ...


class TicketingAdapter(Adapter):
    """Mirrors incidents to an outside tracker. OpsPilot's own tables stay the system of record."""

    @abstractmethod
    async def create(self, title: str, description: str, severity: str | None) -> str | None: ...

    @abstractmethod
    async def comment(self, external_ref: str, body: str) -> None: ...

    @abstractmethod
    async def set_status(self, external_ref: str, status: str) -> bool: ...
