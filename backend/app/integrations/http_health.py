from __future__ import annotations

import time
from datetime import UTC, datetime

import httpx

from app.core.errors import NotConfiguredError
from app.integrations.base import CheckResult, HealthAdapter, HealthResult
from app.models.enums import DataMode


class HttpHealth(HealthAdapter):
    """Requests the health address stored in the service catalogue. An address never comes from a model."""

    name, mode = "http", DataMode.LIVE

    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._http = httpx.AsyncClient(timeout=10, follow_redirects=False, transport=transport)

    async def health(self, service: str, health_url: str | None) -> HealthResult:
        if not health_url:
            raise NotConfiguredError(f"{service} has no health address in the service catalogue")
        now = datetime.now(UTC).isoformat()
        started = time.monotonic()
        try:
            reply = await self._http.get(health_url)
        except httpx.HTTPError as exc:
            return HealthResult(
                service=service, status="unreachable", detail=type(exc).__name__, checked_at=now
            )
        latency = round((time.monotonic() - started) * 1000, 1)
        status = "healthy" if reply.is_success else "critical" if reply.status_code >= 500 else "degraded"
        return HealthResult(
            service=service,
            status=status,
            http_status=reply.status_code,
            latency_ms=latency,
            detail=reply.text[:300],
            checked_at=now,
        )

    async def check(self) -> CheckResult:
        return CheckResult(ok=True, detail="Uses the health address of each service in the catalogue")
