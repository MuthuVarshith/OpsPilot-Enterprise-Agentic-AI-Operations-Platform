"""The two tools that touch a project's code: run it in the sandbox, and hand over a tested fix."""

from __future__ import annotations

import uuid
from typing import Literal

from pydantic import BaseModel, Field

from app.code.changes import Edit, NewTest, apply_edits
from app.code.sandbox import SandboxResult
from app.core.errors import NotFoundError
from app.models import CodeProject
from app.models.enums import ProjectSource
from app.tools.base import ToolContext, ToolInput


class SandboxRunInput(ToolInput):
    project_id: uuid.UUID
    commit: str = Field(pattern=r"^[0-9a-f]{40}$")
    test: NewTest | None = Field(None, description="A test file to add before the run")
    edits: list[Edit] = Field(default=[], max_length=8, description="Changes to try before the run")
    only_new_test: bool = Field(
        False, description="Run only the added test, and record which lines it reaches"
    )


class PullRequestInput(ToolInput):
    project_id: uuid.UUID
    project: str = Field(max_length=100)
    commit: str = Field(pattern=r"^[0-9a-f]{40}$")
    branch: str = Field(pattern=r"^opspilot/[a-z0-9-]{1,80}$")
    title: str = Field(min_length=1, max_length=250)
    body: str = Field(max_length=40_000)
    edits: list[Edit] = Field(min_length=1, max_length=8)
    test: NewTest


class Delivery(BaseModel):
    kind: Literal["pull_request", "patch"]
    detail: str
    url: str | None = None
    number: int | None = None


async def _project(ctx: ToolContext, project_id: uuid.UUID) -> CodeProject:
    async with ctx.deps.db.session() as s:
        project = await s.get(CodeProject, project_id)
        if project is None:
            raise NotFoundError("This project does not exist")
        return project


async def run_tests_in_sandbox(ctx: ToolContext, a: SandboxRunInput) -> SandboxResult:
    snapshot = await ctx.deps.source.load(await _project(ctx, a.project_id), a.commit)
    return await ctx.deps.sandbox.run(snapshot, test=a.test, edits=a.edits, only_new_test=a.only_new_test)


async def open_pull_request(ctx: ToolContext, a: PullRequestInput) -> Delivery:
    project = await _project(ctx, a.project_id)
    snapshot = await ctx.deps.source.load(project, a.commit)
    files = {**apply_edits(snapshot, a.edits), a.test.path: a.test.content}
    if project.source == ProjectSource.SAMPLE:
        return Delivery(
            kind="patch", detail="The sample project has no repository, so the fix is ready as a patch file"
        )
    if not ctx.deps.github.can_write:
        return Delivery(
            kind="patch",
            detail="No GITHUB_TOKEN is set on the server, so the fix is ready as a patch file and not as a pull request",
        )
    assert project.repository
    prefix = f"{project.subdirectory.strip('/')}/" if project.subdirectory else ""
    pull = await ctx.deps.github.open_pull_request(
        project.repository,
        base=project.branch,
        commit=a.commit,
        branch=a.branch,
        title=a.title,
        body=a.body,
        files={prefix + path: (text, path in snapshot.executable) for path, text in files.items()},
    )
    return Delivery(
        kind="pull_request",
        detail=f"Pull request {pull['number']} is open in {project.repository}. A person has to merge it",
        url=pull["url"],
        number=pull["number"],
    )
