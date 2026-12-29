"""The client of the sandbox runner, and the rules for what a test result means."""

from __future__ import annotations

import base64
from typing import Any, Literal

import httpx
from pydantic import BaseModel, Field

from app.code.changes import Edit, NewTest, apply_edits
from app.code.source import Snapshot, is_test_path
from app.core.config import Settings
from app.core.errors import NotConfiguredError
from app.integrations.http import request_json

Status = Literal[
    "passed", "failed", "broken", "no_tests", "timeout", "out_of_memory", "crashed", "install_failed"
]  # fmt: skip


class Frame(BaseModel):
    path: str
    line: int
    function: str
    code: str = ""


class TestOutcome(BaseModel):
    __test__ = False
    id: str
    outcome: Literal["passed", "failed", "skipped", "xfailed"]
    phase: str | None = None
    exception: str | None = None
    message: str | None = None
    frames: list[Frame] = []


class CollectionError(BaseModel):
    id: str
    message: str


class SandboxResult(BaseModel):
    status: Status
    tests: list[TestOutcome] = []
    collection_errors: list[CollectionError] = []
    lines: dict[str, list[int]] = Field(default={}, description="Project lines that the tests ran, by file")
    output: str = ""
    exit_code: int | None = None
    duration_ms: int = 0
    install_ms: int = 0
    container_ms: int = 0
    limits: dict[str, Any] = {}

    def names(self, outcome: str) -> set[str]:
        return {t.id for t in self.tests if t.outcome == outcome}

    @property
    def failures(self) -> list[TestOutcome]:
        return [t for t in self.tests if t.outcome == "failed"]


class SandboxClient:
    def __init__(self, settings: Settings, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.configured = bool(settings.sandbox_url and settings.sandbox_token)
        token = settings.sandbox_token.get_secret_value() if settings.sandbox_token else ""
        self._http = httpx.AsyncClient(
            base_url=settings.sandbox_url or "http://sandbox.invalid",
            headers={"Authorization": f"Bearer {token}"},
            timeout=httpx.Timeout(settings.sandbox_wait_seconds, connect=10),
            transport=transport,
        )

    async def info(self) -> dict[str, Any]:
        self._require()
        return await request_json(self._http, "The sandbox", "GET", "/info")

    async def run(
        self,
        snapshot: Snapshot,
        *,
        test: NewTest | None = None,
        edits: list[Edit] | None = None,
        only_new_test: bool = False,
    ) -> SandboxResult:
        self._require()
        changes = apply_edits(snapshot, edits) if edits else {}
        if test:
            changes[test.path] = test.content
        body = {
            "archive": base64.b64encode(snapshot.archive(changes)).decode(),
            "requirements": snapshot.requirements(),
            "tests": [test.path] if test and only_new_test else [],
            "trace": only_new_test,
        }
        return SandboxResult.model_validate(
            await request_json(self._http, "The sandbox", "POST", "/runs", json=body)
        )

    def _require(self) -> None:
        if not self.configured:
            raise NotConfiguredError(
                "Set SANDBOX_URL and SANDBOX_TOKEN on the server to run code in the sandbox"
            )

    async def aclose(self) -> None:
        await self._http.aclose()


Verdict = Literal["reproduced", "not_reproduced", "bad_test", "no_result"]


def judge_reproduction(result: SandboxResult) -> tuple[Verdict, str]:
    """Is this failure the project's fault, or is the new test itself wrong? The text explains it to people and models."""
    if result.status in ("install_failed", "crashed", "out_of_memory"):
        return "no_result", f"The sandbox run ended without a result ({result.status.replace('_', ' ')})"
    if result.collection_errors:
        return "bad_test", f"The test file could not be loaded: {result.collection_errors[0].message[-600:]}"
    if result.status == "timeout":
        return "bad_test", "The test did not finish in time"
    if not result.failures:
        if result.names("passed"):
            return "not_reproduced", "The test passed, so the code already does what the test expects"
        return "bad_test", "No test ran"
    ran_code = any(lines for path, lines in result.lines.items() if not is_test_path(path))
    if not ran_code:
        return "bad_test", "The test failed without running any code of the project"
    for failure in result.failures:
        text = f"{failure.exception}: {failure.message}"
        if failure.phase != "call":
            continue
        if any(not is_test_path(f.path) for f in failure.frames):
            return "reproduced", f"The project's code raised {text}"
        if failure.exception in ("AssertionError", "Failed"):
            return "reproduced", f"The result was not what the test expects. {text}"
    first = result.failures[0]
    return "bad_test", f"The test itself is wrong. {first.exception}: {first.message}"


def same_failure(a: SandboxResult, b: SandboxResult) -> bool:
    return {(t.id, t.exception) for t in a.failures} == {(t.id, t.exception) for t in b.failures}


def judge_fix(before: SandboxResult, after: SandboxResult, new_test: str) -> tuple[bool, str]:
    """The new test must pass, and every test that passed before must still pass."""
    mine = [t for t in after.tests if t.id.split("::")[0] == new_test]
    if after.status in ("timeout", "out_of_memory", "crashed", "install_failed"):
        return False, f"The run with the fix ended without a result ({after.status.replace('_', ' ')})"
    failing = [t for t in mine if t.outcome != "passed"]
    if not mine or failing:
        detail = f"{failing[0].exception}: {failing[0].message}" if failing else "It did not run"
        return False, f"The new test still fails with the fix. {detail}"
    lost = sorted(before.names("passed") - after.names("passed"))
    if lost:
        return False, f"The fix breaks tests that passed before: {', '.join(lost[:5])}"
    return True, "The new test passes, and every test that passed before still passes"
