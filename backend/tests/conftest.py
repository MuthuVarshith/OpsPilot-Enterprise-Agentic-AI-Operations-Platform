"""Tests run against a real PostgreSQL with pgvector and a real Redis. Only models and outside systems are replaced.

Set TEST_DATABASE_URL and TEST_REDIS_URL to use other servers. The database named there is dropped and created again.
"""

from __future__ import annotations

import asyncio
import os
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import timedelta
from typing import Any

import httpx
import psycopg
import pytest
from alembic import command
from alembic.config import Config

from app.code.github import GitHubClient
from app.container import Container, build_container
from app.core.config import Settings
from app.integrations.lab import LabClient
from app.llm.router import LLMRouter
from app.main import create_app
from app.models.enums import WorkflowStatus
from demolab.main import create_app as create_lab
from tests.sandbox import LocalEngine, local_sandbox

PASSWORD = "test-password-123"
WORKER = os.getenv("PYTEST_XDIST_WORKER", "")  # each parallel worker has its own database and Redis database
URL = os.getenv("TEST_DATABASE_URL", "postgresql+psycopg://opspilot:opspilot@localhost:5432/opspilot_test")
REDIS_URL = os.getenv("TEST_REDIS_URL", "redis://localhost:6379/15")
if WORKER:
    URL = URL.removesuffix("_test") + f"_{WORKER}_test"
    REDIS_URL = REDIS_URL.rpartition("/")[0] + f"/{14 - int(WORKER.removeprefix('gw'))}"


def make_settings(**changes: Any) -> Settings:
    values: dict[str, Any] = {
        "environment": "test",
        "database_url": URL,
        "redis_url": REDIS_URL,
        "embedding_backend": "hashing",
        "seed_password": PASSWORD,
        "llm_provider": "mock",
        "llm_fallback_provider": "none",
        "verification_checks": 2,
        "verification_interval_seconds": 0.02,
        "llm_backoff_base_seconds": 0.001,
        "login_rate_limit": 1000,
        "api_rate_limit": 100_000,
        "log_level": "ERROR",
        "gemini_api_key": None,
        "nvidia_api_key": None,
        "github_token": None,
    }
    return Settings(_env_file=None, **{**values, **changes})


@pytest.fixture(scope="session")
def database() -> None:
    base, _, name = URL.replace("postgresql+psycopg://", "postgresql://").rpartition("/")
    assert name.endswith("_test"), "refusing to drop a database whose name does not end in _test"
    with psycopg.connect(f"{base}/postgres", autocommit=True) as c:
        c.execute(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        c.execute(f'CREATE DATABASE "{name}"')
    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", URL)
    command.upgrade(config, "head")


@pytest.fixture(scope="session")
def lab_app() -> Any:
    """The simulator moves in ticks of five seconds. Here time jumps ahead after every action, so tests need not wait."""
    app = create_lab("demo-lab-token")
    lab, record = app.state.lab, app.state.lab._record

    def record_and_jump(*args: Any, **kwargs: Any) -> dict[str, Any]:
        entry = record(*args, **kwargs)
        lab.advance(lab.now + timedelta(seconds=30))
        return entry

    lab._record = record_and_jump
    return app


@asynccontextmanager
async def running(
    lab_app: Any,
    *,
    llm: LLMRouter | None = None,
    github: GitHubClient | None = None,
    start: bool = False,
    **changes: Any,
) -> AsyncIterator[Container]:
    settings = make_settings(**changes)
    lab = LabClient(settings, httpx.ASGITransport(lab_app))
    engine = LocalEngine()
    sandbox = local_sandbox(settings, engine)
    async with build_container(
        settings, llm=llm, lab=lab, sandbox=sandbox, github=github, start=start
    ) as container:
        container.sandbox_engine = engine  # type: ignore[attr-defined]
        yield container


@pytest.fixture(scope="session")
async def container(database: None, lab_app: Any) -> AsyncIterator[Container]:
    async with running(lab_app) as c:
        await c.redis.flushdb()
        await c.prepare_knowledge()
        assert c.knowledge_state["ready"], c.knowledge_state
        yield c


class Api(httpx.AsyncClient):
    """An HTTP client that is signed in as one user."""

    async def ok(self, method: str, path: str, **kwargs: Any) -> Any:
        reply = await self.request(method, path, **kwargs)
        assert reply.is_success, f"{method} {path}: {reply.status_code} {reply.text}"
        return reply.json() if reply.content else None

    async def fails(self, status: int, method: str, path: str, **kwargs: Any) -> dict[str, Any]:
        reply = await self.request(method, path, **kwargs)
        assert reply.status_code == status, f"{method} {path}: {reply.status_code} {reply.text}"
        return reply.json()["error"]


def client_for(container: Container) -> Api:
    app = create_app(container.settings, container)
    app.state.container = container
    return Api(
        transport=httpx.ASGITransport(app, raise_app_exceptions=False),
        base_url="http://test/api/v1",
        timeout=60,
    )


async def signed_in(container: Container, who: str) -> Api:
    client = client_for(container)
    session = await client.ok(
        "POST", "/auth/login", json={"email": f"{who}@opspilot.example", "password": PASSWORD}
    )
    client.headers["Authorization"] = f"Bearer {session['access_token']}"
    return client


@pytest.fixture(scope="session")
async def admin(container: Container) -> Api:
    return await signed_in(container, "admin")


@pytest.fixture(scope="session")
async def operator(container: Container) -> Api:
    return await signed_in(container, "operator")


@pytest.fixture(scope="session")
async def approver(container: Container) -> Api:
    return await signed_in(container, "approver")


@pytest.fixture(scope="session")
async def tester(container: Container) -> Api:
    return await signed_in(container, "tester")


@pytest.fixture(scope="session")
async def viewer(container: Container) -> Api:
    return await signed_in(container, "viewer")


async def until(api: Api, workflow_id: str, *statuses: str, seconds: float = 30) -> dict[str, Any]:
    async with asyncio.timeout(seconds):
        while True:
            workflow = await api.ok("GET", f"/workflows/{workflow_id}")
            if workflow["status"] in statuses:
                return workflow
            assert workflow["status"] not in {"failed", "paused", "cancelled", "completed"}, workflow[
                "status_reason"
            ]
            await asyncio.sleep(0.03)


Start = Callable[[str], Awaitable[dict[str, Any]]]


@pytest.fixture
async def start(operator: Api) -> AsyncIterator[Start]:
    """Start a scenario and wait for the approval request. Cancels what a failed test left behind."""
    started: list[str] = []

    async def run(scenario: str) -> dict[str, Any]:
        workflow_id = (await operator.ok("POST", f"/demo/scenarios/{scenario}/start"))["workflow_id"]
        started.append(workflow_id)
        return await until(operator, workflow_id, WorkflowStatus.WAITING_APPROVAL)

    yield run
    for workflow_id in started:
        if (await operator.ok("GET", f"/workflows/{workflow_id}"))["status"] in (
            "running",
            "queued",
            "waiting_approval",
            "paused",
        ):
            await operator.ok("POST", f"/workflows/{workflow_id}/cancel")


def pending(workflow: dict[str, Any]) -> dict[str, Any]:
    return next(a for a in workflow["approvals"] if a["status"] == "pending")


async def add_user(admin: Api, container: Container, role: str) -> tuple[Api, str]:
    email = f"{uuid.uuid4().hex[:10]}@opspilot.example"
    user = await admin.ok(
        "POST", "/users", json={"email": email, "full_name": "Temp", "password": PASSWORD, "role": role}
    )
    client = client_for(container)
    session = await client.ok("POST", "/auth/login", json={"email": email, "password": PASSWORD})
    client.headers["Authorization"] = f"Bearer {session['access_token']}"
    return client, user["id"]
