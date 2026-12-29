from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from pydantic import BaseModel, ConfigDict

from app.models.enums import DataMode, Risk
from app.security.principal import Principal

if TYPE_CHECKING:
    from app.code.github import GitHubClient
    from app.code.sandbox import SandboxClient
    from app.code.source import SourceService
    from app.database.session import Database
    from app.integrations.hub import IntegrationHub
    from app.rag.service import KnowledgeService


class ToolInput(BaseModel):
    """Unknown arguments are an error, so a model cannot smuggle extra parameters past validation."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


@dataclass(frozen=True, slots=True)
class ToolDeps:
    db: Database
    hub: IntegrationHub
    knowledge: KnowledgeService
    source: SourceService
    sandbox: SandboxClient
    github: GitHubClient


@dataclass(slots=True)
class ToolContext:
    deps: ToolDeps
    principal: Principal
    workflow_id: uuid.UUID | None = None
    agent_execution_id: uuid.UUID | None = None
    agent: str | None = None

    @property
    def actor(self) -> str:
        """The name external systems see for an action."""
        return f"opspilot ({self.principal.email})"


@dataclass(frozen=True, slots=True)
class RetryPolicy:
    attempts: int = 3
    delay_seconds: float = 0.5


NO_RETRY = RetryPolicy(attempts=1)


@dataclass(frozen=True, slots=True)
class ToolSpec:
    name: str
    category: str
    description: str
    input_model: type[ToolInput]
    output_model: type[BaseModel]
    permission: str
    risk: Risk
    handler: Callable[[ToolContext, Any], Awaitable[BaseModel]]
    capability: str | None = None  # which integration answers. None means OpsPilot's own database
    timeout_seconds: float = 20.0
    retry: RetryPolicy = field(default_factory=RetryPolicy)
    audited: bool = True

    def __post_init__(self) -> None:
        if self.risk is Risk.SENSITIVE and self.retry.attempts != 1:
            raise ValueError(f"{self.name}: a sensitive tool must not be retried automatically")


@dataclass(slots=True)
class ToolResult:
    ok: bool
    ref: str
    tool: str
    output: dict[str, Any] | None = None
    error_code: str | None = None
    error: str | None = None
    adapter: str | None = None
    mode: DataMode | None = None
    execution_id: uuid.UUID | None = None

    def for_model(self) -> dict[str, Any]:
        if self.ok:
            return {"ref": self.ref, "tool": self.tool, "data_source": self.mode, "result": self.output}
        return {"ref": self.ref, "tool": self.tool, "error": self.error, "error_code": self.error_code}


class ToolRegistry:
    def __init__(self) -> None:
        self._tools: dict[str, ToolSpec] = {}

    def register(self, spec: ToolSpec) -> None:
        if spec.name in self._tools:
            raise ValueError(f"Tool {spec.name} is registered twice")
        self._tools[spec.name] = spec

    def get(self, name: str) -> ToolSpec | None:
        return self._tools.get(name)

    def all(self) -> list[ToolSpec]:
        return list(self._tools.values())

    def actions(self) -> list[ToolSpec]:
        """What a remediation plan for a running service may contain. A code change is not one of them."""
        return [t for t in self._tools.values() if t.risk is Risk.SENSITIVE and t.category != "code"]
