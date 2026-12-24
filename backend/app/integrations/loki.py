from __future__ import annotations

import json
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx

from app.core.config import Settings
from app.core.errors import IntegrationError, NotConfiguredError
from app.integrations.base import CheckResult, LogEntry, LogPage, LogsAdapter
from app.integrations.http import request_json
from app.models.enums import DataMode


def _quoted(value: str) -> str:
    """A LogQL string literal. JSON escaping is a subset of Go's, so the value cannot break out of the quotes."""
    return json.dumps(value)


class LokiLogs(LogsAdapter):
    """Expects streams labelled `service` and `level`, with JSON or plain text lines."""

    name, mode = "loki", DataMode.LIVE

    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None) -> None:
        if not settings.loki_url:
            raise NotConfiguredError("Set LOKI_URL to use Loki")
        self._http = httpx.AsyncClient(base_url=settings.loki_url, timeout=20, transport=transport)

    @staticmethod
    def build_query(service: str | None, level: str | None, contains: str | None) -> str:
        labels = [f"service={_quoted(service)}" if service else 'service=~".+"']
        if level:
            labels.append(f"level={_quoted(level)}")
        query = "{" + ", ".join(labels) + "}"
        return f"{query} |= {_quoted(contains)}" if contains else query

    async def search(self, service, level, contains, minutes, limit) -> LogPage:  # type: ignore[no-untyped-def]
        end = datetime.now(UTC)
        query = self.build_query(service, level, contains)
        window = {
            "start": int((end - timedelta(minutes=minutes)).timestamp() * 1e9),
            "end": int(end.timestamp() * 1e9),
        }
        data = await request_json(
            self._http,
            "Loki",
            "GET",
            "/loki/api/v1/query_range",
            params={"query": query, **window, "limit": limit, "direction": "backward"},
        )
        entries: list[LogEntry] = []
        for stream in data["data"]["result"]:
            for nanos, line in stream["values"]:
                entries.append(self._entry(stream["stream"], nanos, line))
        entries.sort(key=lambda e: e.timestamp, reverse=True)
        count = await request_json(
            self._http,
            "Loki",
            "GET",
            "/loki/api/v1/query",
            params={"query": f"sum(count_over_time({query} [{minutes}m]))", "time": window["end"]},
        )
        result = count["data"]["result"]
        return LogPage(
            total=int(float(result[0]["value"][1])) if result else len(entries), entries=entries[:limit]
        )

    @staticmethod
    def _entry(labels: dict[str, str], nanos: str, line: str) -> LogEntry:
        fields: dict[str, Any] = {}
        try:
            parsed = json.loads(line)
            if isinstance(parsed, dict):
                fields = parsed
        except ValueError:
            pass
        return LogEntry.model_validate(
            {
                **{k: v for k, v in fields.items() if k in LogEntry.model_fields},
                "timestamp": datetime.fromtimestamp(int(nanos) / 1e9, UTC).isoformat(),
                "service": labels.get("service", "unknown"),
                "level": labels.get("level", "UNKNOWN").upper(),
                "message": str(fields.get("message", line)),
            }
        )

    async def check(self) -> CheckResult:
        try:
            await request_json(self._http, "Loki", "GET", "/loki/api/v1/labels")
        except IntegrationError as exc:
            return CheckResult(ok=False, detail=exc.message)
        return CheckResult(ok=True, detail="Loki answered")
