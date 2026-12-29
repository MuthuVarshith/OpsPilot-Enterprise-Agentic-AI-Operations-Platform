"""Request and response bodies."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.models.enums import IncidentStatus, IncidentType, RoleName, Severity


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Out(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class ErrorDetail(BaseModel):
    code: str
    message: str
    details: Any = None
    correlation_id: str | None = None


class ErrorBody(BaseModel):
    error: ErrorDetail


class Page[T](BaseModel):
    items: list[T]
    total: int
    limit: int
    offset: int


class LoginBody(Body):
    email: str = Field(max_length=320)
    password: str = Field(max_length=200)


class UserOut(Out):
    id: uuid.UUID
    email: str
    full_name: str
    role: str
    is_active: bool = True
    permissions: list[str] = []
    last_login_at: datetime | None = None


class Session(BaseModel):
    access_token: str
    token_type: str = "bearer"  # noqa: S105
    expires_in: int
    user: UserOut


class UserCreate(Body):
    email: str = Field(pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$", max_length=320)
    full_name: str = Field(min_length=1, max_length=200)
    password: str = Field(min_length=12, max_length=200)
    role: RoleName


class UserPatch(Body):
    role: RoleName | None = None
    is_active: bool | None = None


class ServiceBody(Body):
    kind: str = Field(min_length=1, max_length=40)
    description: str = Field(min_length=1, max_length=2000)
    owner_team: str = Field(min_length=1, max_length=100)
    environment: str = Field(default="production", min_length=1, max_length=40)
    health_url: str | None = Field(default=None, pattern=r"^https?://[^\s]+$", max_length=500)
    depends_on: list[str] = Field(default=[], max_length=50)


class IncidentCreate(Body):
    title: str = Field(min_length=5, max_length=300)
    description: str = Field(min_length=10, max_length=20_000)
    severity: Severity | None = None
    service: str | None = Field(None, max_length=100)
    environment: str | None = Field(None, max_length=40)


class BugCreate(Body):
    title: str = Field(min_length=5, max_length=300)
    description: str = Field(min_length=10, max_length=20_000)
    project_id: uuid.UUID
    steps: str = Field(min_length=5, max_length=20_000, description="What the tester did, one step per line")
    expected: str = Field(min_length=1, max_length=5000)
    actual: str = Field(min_length=1, max_length=5000)
    severity: Severity | None = None


class ProjectBody(Body):
    name: str = Field(pattern=r"^[A-Za-z0-9][\w. -]*$", max_length=100)
    description: str = Field(min_length=1, max_length=2000)
    repository: str = Field(pattern=r"^[\w-]+/[\w.-]+$", description="owner/name on GitHub", max_length=140)
    branch: str = Field(default="main", pattern=r"^\w[\w./-]*$", max_length=200)
    subdirectory: str | None = Field(None, pattern=r"^\w[\w./-]*$", max_length=300)

    @field_validator("repository", "branch", "subdirectory")
    @classmethod
    def _plain_path(cls, v: str | None) -> str | None:
        """These become part of a GitHub address, so they must not be able to point somewhere else."""
        if v and any(part in ("", ".", "..") for part in v.split("/")):
            raise ValueError("must be a plain path")
        return v


class IncidentPatch(Body):
    title: str | None = Field(None, min_length=5, max_length=300)
    description: str | None = Field(None, min_length=10, max_length=20_000)
    severity: Severity | None = None
    incident_type: IncidentType | None = None
    service: str | None = Field(None, max_length=100)
    environment: str | None = Field(None, max_length=40)
    status: IncidentStatus | None = None
    resolution: str | None = Field(None, max_length=5000)

    @field_validator("title", "description", "status")
    @classmethod
    def _required(cls, v: Any) -> Any:
        if v is None:
            raise ValueError("cannot be empty")
        return v


class IncidentOut(BaseModel):
    id: uuid.UUID
    reference: str
    kind: str
    project: str | None = None
    bug: dict[str, str | None] | None = None
    title: str
    description: str
    status: str
    severity: str | None
    incident_type: str | None
    environment: str | None
    service: str | None
    reporter: str
    source: str
    external_ref: str | None
    resolution: str | None
    created_at: datetime
    updated_at: datetime
    resolved_at: datetime | None
    workflow_id: uuid.UUID | None = None
    workflow_status: str | None = None


class CommentBody(Body):
    body: str = Field(min_length=1, max_length=20_000)


class CommentOut(Out):
    id: uuid.UUID
    author_label: str
    body: str
    created_at: datetime


class DecisionBody(Body):
    comment: str | None = Field(None, max_length=2000)


class RejectBody(Body):
    comment: str = Field(min_length=3, max_length=2000, description="Why the action is rejected")


class WorkflowStarted(BaseModel):
    workflow_id: uuid.UUID


class IntegrationPatch(Body):
    adapter: str = Field(max_length=40)


class ToolRunBody(Body):
    arguments: dict[str, Any] = Field(default_factory=dict)


class ScenarioStarted(BaseModel):
    incident_id: uuid.UUID
    workflow_id: uuid.UUID | None
