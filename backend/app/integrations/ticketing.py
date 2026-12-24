from __future__ import annotations

from typing import Any
from urllib.parse import quote

import httpx

from app.core.config import Settings
from app.core.errors import IntegrationError, NotConfiguredError
from app.integrations.base import CheckResult, TicketingAdapter
from app.integrations.http import request_json
from app.models.enums import DataMode


class LocalTicketing(TicketingAdapter):
    """OpsPilot's own incident tables. There is no outside system to mirror to."""

    name, mode = "local", DataMode.LOCAL

    async def create(self, title: str, description: str, severity: str | None) -> None:
        return None

    async def comment(self, external_ref: str, body: str) -> None:
        return None

    async def set_status(self, external_ref: str, status: str) -> bool:
        return False

    async def check(self) -> CheckResult:
        return CheckResult(ok=True, detail="Incidents are kept in OpsPilot")


def _document(text: str) -> dict[str, Any]:
    """Jira Cloud wants rich text in its own document format."""
    return {
        "type": "doc",
        "version": 1,
        "content": [
            {"type": "paragraph", "content": [{"type": "text", "text": p}]}
            for p in text.split("\n")
            if p.strip()
        ]
        or [{"type": "paragraph", "content": []}],
    }


class JiraTicketing(TicketingAdapter):
    """Jira Cloud REST API v3."""

    name, mode = "jira", DataMode.LIVE
    # OpsPilot status to Jira status category, which is the same on every site however its workflow is named.
    CATEGORY = {"open": "new", "closed": "done", "resolved": "done"}

    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None) -> None:
        if not (
            settings.jira_base_url
            and settings.jira_email
            and settings.jira_api_token
            and settings.jira_project_key
        ):
            raise NotConfiguredError(
                "Set JIRA_BASE_URL, JIRA_EMAIL, JIRA_API_TOKEN and JIRA_PROJECT_KEY to use Jira"
            )
        self._project = settings.jira_project_key
        self._http = httpx.AsyncClient(
            base_url=settings.jira_base_url.rstrip("/") + "/rest/api/3",
            timeout=20,
            transport=transport,
            auth=(settings.jira_email, settings.jira_api_token.get_secret_value()),
        )

    async def _call(self, method: str, path: str, **kwargs: Any) -> Any:
        return await request_json(self._http, "Jira", method, path, **kwargs)

    async def create(self, title: str, description: str, severity: str | None) -> str:
        labels = ["opspilot", *([f"severity-{severity}"] if severity else [])]
        fields = {
            "project": {"key": self._project},
            "issuetype": {"name": "Task"},
            "summary": title[:255],
            "description": _document(description),
            "labels": labels,
        }
        return (await self._call("POST", "/issue", json={"fields": fields}))["key"]

    async def comment(self, external_ref: str, body: str) -> None:
        await self._call("POST", f"/issue/{quote(external_ref)}/comment", json={"body": _document(body)})

    async def set_status(self, external_ref: str, status: str) -> bool:
        wanted = self.CATEGORY.get(status, "indeterminate")
        path = f"/issue/{quote(external_ref)}/transitions"
        for transition in (await self._call("GET", path))["transitions"]:
            if transition["to"]["statusCategory"]["key"] == wanted:
                await self._call("POST", path, json={"transition": {"id": transition["id"]}})
                return True
        return False

    async def check(self) -> CheckResult:
        try:
            await self._call("GET", f"/project/{quote(self._project)}")
        except IntegrationError as exc:
            return CheckResult(ok=False, detail=exc.message)
        return CheckResult(ok=True, detail=f"Project {self._project} is reachable")
