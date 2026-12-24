"""Chooses the adapter for each capability. A live adapter that is not configured raises, it never falls back to simulated data."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from app.core.config import Settings
from app.core.errors import InvalidInputError
from app.integrations.base import (
    Adapter,
    HealthAdapter,
    InfrastructureAdapter,
    LogsAdapter,
    MetricsAdapter,
    TicketingAdapter,
)
from app.integrations.http_health import HttpHealth
from app.integrations.kubernetes import KubernetesInfrastructure
from app.integrations.lab import LabClient, LabHealth, LabInfrastructure, LabLogs, LabMetrics
from app.integrations.loki import LokiLogs
from app.integrations.prometheus import PrometheusMetrics
from app.integrations.ticketing import JiraTicketing, LocalTicketing
from app.models.enums import DataMode


@dataclass(frozen=True)
class AdapterOption:
    name: str
    label: str
    mode: DataMode
    build: Callable[[], Adapter]
    requires: tuple[str, ...] = ()


@dataclass(frozen=True)
class Capability:
    name: str
    label: str
    default: str
    options: dict[str, AdapterOption] = field(default_factory=dict)


class IntegrationHub:
    def __init__(self, settings: Settings, lab: LabClient | None = None) -> None:
        self.lab = lab or LabClient(settings)
        self._settings = settings
        self._selected: dict[str, str] = {}
        self._cache: dict[tuple[str, str], Adapter] = {}

        def cap(name: str, label: str, *options: AdapterOption) -> Capability:
            return Capability(name, label, options[0].name, {o.name: o for o in options})

        sim, live = DataMode.SIMULATED, DataMode.LIVE
        self.capabilities = {
            c.name: c
            for c in [
                cap(
                    "ticketing",
                    "Ticketing",
                    AdapterOption("local", "OpsPilot incidents", DataMode.LOCAL, LocalTicketing),
                    AdapterOption(
                        "jira",
                        "Jira Cloud",
                        live,
                        lambda: JiraTicketing(settings),
                        ("jira_base_url", "jira_email", "jira_api_token", "jira_project_key"),
                    ),
                ),
                cap(
                    "logs",
                    "Logs",
                    AdapterOption("lab", "Demo lab", sim, lambda: LabLogs(self.lab)),
                    AdapterOption("loki", "Grafana Loki", live, lambda: LokiLogs(settings), ("loki_url",)),
                ),
                cap(
                    "metrics",
                    "Metrics",
                    AdapterOption("lab", "Demo lab", sim, lambda: LabMetrics(self.lab)),
                    AdapterOption(
                        "prometheus",
                        "Prometheus",
                        live,
                        lambda: PrometheusMetrics(settings),
                        ("prometheus_url",),
                    ),
                ),
                cap(
                    "health",
                    "Health checks",
                    AdapterOption("lab", "Demo lab", sim, lambda: LabHealth(self.lab)),
                    AdapterOption("http", "HTTP health endpoints", live, HttpHealth),
                ),
                cap(
                    "infrastructure",
                    "Infrastructure",
                    AdapterOption("lab", "Demo lab", sim, lambda: LabInfrastructure(self.lab)),
                    AdapterOption(
                        "kubernetes",
                        "Kubernetes",
                        live,
                        lambda: KubernetesInfrastructure(settings),
                        ("kubernetes_api_url", "kubernetes_token"),
                    ),
                ),
            ]
        }

    def missing_settings(self, capability: str, adapter: str) -> list[str]:
        option = self.option(capability, adapter)
        return [name.upper() for name in option.requires if not getattr(self._settings, name)]

    def option(self, capability: str, adapter: str) -> AdapterOption:
        cap = self.capabilities.get(capability)
        if cap is None or adapter not in cap.options:
            raise InvalidInputError(f"{adapter} is not an adapter for {capability}")
        return cap.options[adapter]

    def select(self, capability: str, adapter: str) -> None:
        self.option(capability, adapter)
        self._selected[capability] = adapter

    def selected(self, capability: str) -> str:
        return self._selected.get(capability, self.capabilities[capability].default)

    def adapter(self, capability: str, name: str | None = None) -> Any:
        name = name or self.selected(capability)
        key = (capability, name)
        if key not in self._cache:
            self._cache[key] = self.option(capability, name).build()
        return self._cache[key]

    @property
    def logs(self) -> LogsAdapter:
        return self.adapter("logs")

    @property
    def metrics(self) -> MetricsAdapter:
        return self.adapter("metrics")

    @property
    def health(self) -> HealthAdapter:
        return self.adapter("health")

    @property
    def infrastructure(self) -> InfrastructureAdapter:
        return self.adapter("infrastructure")

    @property
    def ticketing(self) -> TicketingAdapter:
        return self.adapter("ticketing")
