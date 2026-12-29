"""The few GitHub calls OpsPilot makes. It reads one commit, and after an approval it opens a pull request. It never merges."""

from __future__ import annotations

from typing import Any

import httpx

from app.core.config import Settings
from app.core.errors import IntegrationError, NotConfiguredError
from app.integrations.http import request_json

MAX_DOWNLOAD = 40_000_000


class GitHubClient:
    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._token = settings.github_token.get_secret_value() if settings.github_token else None
        headers = {"Accept": "application/vnd.github+json", "User-Agent": "opspilot"}
        if self._token:
            headers["Authorization"] = f"Bearer {self._token}"
        # httpx drops the token when GitHub redirects the archive download to another host.
        self._http = httpx.AsyncClient(
            base_url="https://api.github.com",
            timeout=30,
            headers=headers,
            transport=transport,
            follow_redirects=True,
        )

    @property
    def can_write(self) -> bool:
        return self._token is not None

    async def _call(self, method: str, path: str, **kwargs: Any) -> Any:
        return await request_json(self._http, "GitHub", method, path, **kwargs)

    async def head(self, repository: str, branch: str) -> str:
        return (await self._call("GET", f"/repos/{repository}/commits/{branch}"))["sha"]

    async def archive(self, repository: str, commit: str) -> bytes:
        try:
            async with self._http.stream("GET", f"/repos/{repository}/tarball/{commit}") as reply:
                if reply.status_code >= 400:
                    raise IntegrationError(
                        f"GitHub answered {reply.status_code} for the source of {repository}",
                        transient=reply.status_code in (429, 500, 502, 503, 504),
                    )
                data = bytearray()
                async for chunk in reply.aiter_bytes():
                    data += chunk
                    if len(data) > MAX_DOWNLOAD:
                        raise IntegrationError("The repository is too large to download")
                return bytes(data)
        except httpx.HTTPError as exc:
            raise IntegrationError(f"Cannot reach GitHub: {type(exc).__name__}", transient=True) from exc

    async def open_pull_request(
        self,
        repository: str,
        *,
        base: str,
        commit: str,
        branch: str,
        title: str,
        body: str,
        files: dict[str, tuple[str, bool]],
    ) -> dict[str, Any]:
        """One commit on a new branch that starts at the tested commit. `files` maps a path to (text, executable)."""
        if not self.can_write:
            raise NotConfiguredError("Set GITHUB_TOKEN on the server to open pull requests")
        repo = f"/repos/{repository}"
        parent = await self._call("GET", f"{repo}/git/commits/{commit}")
        tree = await self._call(
            "POST",
            f"{repo}/git/trees",
            json={
                "base_tree": parent["tree"]["sha"],
                "tree": [
                    {
                        "path": path,
                        "mode": "100755" if executable else "100644",
                        "type": "blob",
                        "content": text,
                    }
                    for path, (text, executable) in files.items()
                ],
            },
        )
        made = await self._call(
            "POST", f"{repo}/git/commits", json={"message": title, "tree": tree["sha"], "parents": [commit]}
        )
        await self._call("POST", f"{repo}/git/refs", json={"ref": f"refs/heads/{branch}", "sha": made["sha"]})
        pull = await self._call(
            "POST", f"{repo}/pulls", json={"title": title, "body": body, "head": branch, "base": base}
        )
        return {"url": pull["html_url"], "number": pull["number"], "commit": made["sha"]}

    async def aclose(self) -> None:
        await self._http.aclose()
