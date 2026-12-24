from __future__ import annotations

import asyncio
import json
from datetime import UTC, datetime, timedelta

import httpx

from app.core.config import Settings
from app.core.errors import IntegrationError, NotConfiguredError
from app.integrations.base import CheckResult, MetricsAdapter, MetricSeries, MetricSummary
from app.integrations.http import request_json
from app.models.enums import DataMode

# Metric name in OpsPilot, and the PromQL that produces it. `$service` is replaced with an escaped literal.
# These match the demo lab's exporter. Set PROMETHEUS_QUERIES (JSON) to map your own metric names.
DEFAULT_QUERIES = {
    "cpu_percent": "avg(opslab_cpu_percent{service=$service})",
    "memory_percent": "avg(opslab_memory_percent{service=$service})",
    "requests_per_second": "sum(opslab_requests_per_second{service=$service})",
    "latency_p95_ms": "max(opslab_latency_p95_ms{service=$service})",
    "error_rate_percent": "avg(opslab_error_rate_percent{service=$service})",
    "unauthorized_rate_percent": "avg(opslab_unauthorized_rate_percent{service=$service})",
    "replicas": "max(opslab_replicas{service=$service})",
    "db_pool_in_use": "max(opslab_db_pool_in_use{service=$service})",
    "db_pool_size": "max(opslab_db_pool_size{service=$service})",
}


class PrometheusMetrics(MetricsAdapter):
    name, mode = "prometheus", DataMode.LIVE

    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None) -> None:
        if not settings.prometheus_url:
            raise NotConfiguredError("Set PROMETHEUS_URL to use Prometheus")
        self._queries = settings.prometheus_queries or DEFAULT_QUERIES
        self._http = httpx.AsyncClient(base_url=settings.prometheus_url, timeout=20, transport=transport)

    async def _range(
        self, promql: str, start: datetime, end: datetime, step: int
    ) -> list[tuple[float, float]]:
        data = await request_json(
            self._http,
            "Prometheus",
            "GET",
            "/api/v1/query_range",
            params={"query": promql, "start": start.timestamp(), "end": end.timestamp(), "step": step},
        )
        result = data["data"]["result"]
        values = [(float(t), float(v)) for t, v in result[0]["values"]] if result else []
        return [(t, v) for t, v in values if v == v]  # drop NaN

    async def query(self, service: str, minutes: int) -> MetricSeries:
        end = datetime.now(UTC)
        start, step = end - timedelta(minutes=minutes), max(5, minutes)
        literal = json.dumps(service)
        series = await asyncio.gather(
            *(self._range(q.replace("$service", literal), start, end, step) for q in self._queries.values())
        )
        summary: dict[str, MetricSummary] = {}
        points: dict[float, dict[str, object]] = {}
        for name, values in zip(self._queries, series, strict=True):
            if not values:
                continue
            numbers = [v for _, v in values]
            summary[name] = MetricSummary(
                first=numbers[0],
                last=numbers[-1],
                min=min(numbers),
                max=max(numbers),
                avg=round(sum(numbers) / len(numbers), 2),
            )
            for t, v in values:
                points.setdefault(t, {"timestamp": datetime.fromtimestamp(t, UTC).isoformat()})[name] = v
        if not summary:
            raise IntegrationError(f"Prometheus has no metrics for {service}", code="no_data")
        return MetricSeries(service=service, summary=summary, points=[points[t] for t in sorted(points)])

    async def check(self) -> CheckResult:
        try:
            await request_json(self._http, "Prometheus", "GET", "/api/v1/status/buildinfo")
        except IntegrationError as exc:
            return CheckResult(ok=False, detail=exc.message)
        return CheckResult(ok=True, detail="Prometheus answered")
