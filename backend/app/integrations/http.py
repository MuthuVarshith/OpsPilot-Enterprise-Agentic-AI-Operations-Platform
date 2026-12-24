from __future__ import annotations

from typing import Any

import httpx

from app.core.errors import IntegrationError


async def request_json(client: httpx.AsyncClient, system: str, method: str, url: str, **kwargs: Any) -> Any:
    """One place that turns HTTP failures into IntegrationError, and marks which of them are worth retrying."""
    try:
        reply = await client.request(method, url, **kwargs)
    except httpx.TimeoutException as exc:
        raise IntegrationError(f"{system} did not answer in time", transient=True, code="timeout") from exc
    except httpx.HTTPError as exc:
        raise IntegrationError(
            f"Cannot reach {system}: {type(exc).__name__}", transient=True, code="unreachable"
        ) from exc
    if reply.status_code >= 400:
        try:
            body = reply.json()
            message = body.get("message") or body.get("error") or body.get("errorMessages") or body
        except (ValueError, AttributeError):
            message = reply.text
        raise IntegrationError(
            f"{system} answered {reply.status_code}: {str(message)[:300]}",
            transient=reply.status_code in (408, 429, 500, 502, 503, 504),
            code=f"http_{reply.status_code}",
        )
    if not reply.content:
        return None
    try:
        return reply.json()
    except ValueError as exc:
        raise IntegrationError(f"{system} returned something other than JSON") from exc
