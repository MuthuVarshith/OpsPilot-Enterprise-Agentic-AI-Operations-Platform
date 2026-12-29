"""Builds the object graph once. Everything else receives what it needs through its constructor."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

from langgraph.checkpoint.postgres.aio import AsyncPostgresSaver
from psycopg.rows import dict_row
from psycopg_pool import AsyncConnectionPool
from redis.asyncio import Redis
from sqlalchemy import select

from app.code.github import GitHubClient
from app.code.sandbox import SandboxClient
from app.code.source import SourceService
from app.core.config import Settings
from app.database.session import Database
from app.integrations.hub import IntegrationHub
from app.integrations.lab import LabClient
from app.llm.configuration.factory import create_router
from app.llm.router import CallRecord, LLMRouter
from app.models import IntegrationConfiguration, LLMCall
from app.models.enums import TicketKind
from app.observability.logging import get_logger
from app.orchestration.agent_runner import AgentRunner
from app.orchestration.bug_nodes import BugNodes
from app.orchestration.engine import WorkflowEngine
from app.orchestration.graph import build_bug_graph, build_graph
from app.orchestration.nodes import WorkflowNodes
from app.rag.embeddings import EmbedderRegistry
from app.rag.service import KnowledgeService
from app.security.rate_limit import RateLimiter
from app.security.tokens import TokenService
from app.services.approvals import ApprovalService
from app.services.events import EventBus
from app.services.seed import seed_demo, seed_first_admin, seed_knowledge, seed_projects, seed_roles
from app.services.workflows import WorkflowService
from app.tools.base import ToolDeps, ToolRegistry
from app.tools.catalog import build_registry
from app.tools.executor import ToolExecutor, sync_tool_definitions

log = get_logger(__name__)


@dataclass
class Container:
    settings: Settings
    db: Database
    redis: Redis
    hub: IntegrationHub
    llm: LLMRouter
    registry: ToolRegistry
    events: EventBus
    knowledge: KnowledgeService
    executor: ToolExecutor
    tool_deps: ToolDeps
    engine: WorkflowEngine
    workflows: WorkflowService
    approvals: ApprovalService
    tokens: TokenService
    limiter: RateLimiter
    knowledge_state: dict[str, Any] = field(default_factory=lambda: {"ready": False, "error": None})
    background: set[asyncio.Task[None]] = field(default_factory=set)

    async def prepare_knowledge(self) -> None:
        """Loading the embedding model can take a while, so the API does not wait for it."""
        try:
            await self.knowledge.ensure_index()
            if self.settings.demo_mode:
                await seed_knowledge(self.knowledge)
            self.knowledge_state.update(ready=True, error=None)
        except Exception as exc:
            log.exception("knowledge_not_ready")
            self.knowledge_state.update(ready=False, error=f"{type(exc).__name__}: {str(exc)[:300]}")

    def in_background(self, work: Any) -> None:
        task = asyncio.create_task(work)
        self.background.add(task)
        task.add_done_callback(self.background.discard)


async def load_integrations(db: Database, hub: IntegrationHub) -> None:
    async with db.session() as s:
        for row in await s.scalars(select(IntegrationConfiguration)):
            hub.select(row.capability, row.adapter)


@asynccontextmanager
async def build_container(
    settings: Settings,
    *,
    llm: LLMRouter | None = None,
    lab: LabClient | None = None,
    sandbox: SandboxClient | None = None,
    github: GitHubClient | None = None,
    start: bool = True,
) -> AsyncIterator[Container]:
    db = Database(settings)
    redis = Redis.from_url(settings.redis_url, decode_responses=True)
    pool: AsyncConnectionPool[Any] = AsyncConnectionPool(
        settings.psycopg_dsn,
        min_size=1,
        max_size=10,
        open=False,
        kwargs={
            "autocommit": True,
            "prepare_threshold": 0,
            "row_factory": dict_row,
            "options": "-c search_path=langgraph",
        },
    )
    await pool.open()
    engine: WorkflowEngine | None = None
    router: LLMRouter | None = llm
    background: set[asyncio.Task[None]] = set()
    sandbox, github = sandbox or SandboxClient(settings), github or GitHubClient(settings)
    try:
        saver = AsyncPostgresSaver(pool)
        await saver.setup()

        async def record_call(r: CallRecord) -> None:
            async with db.session() as s:
                s.add(
                    LLMCall(
                        workflow_id=r.scope.workflow_id,
                        agent_execution_id=r.scope.agent_execution_id,
                        provider=r.provider,
                        model=r.model,
                        operation=r.operation,
                        ok=r.ok,
                        mocked=r.mocked,
                        is_fallback=r.is_fallback,
                        input_tokens=r.input_tokens,
                        output_tokens=r.output_tokens,
                        latency_ms=r.latency_ms,
                        retries=r.retries,
                        error=r.error,
                    )
                )

        if router is None:
            router = create_router(settings)
        router.record_with(record_call)
        hub = IntegrationHub(settings, lab)
        events = EventBus(db, redis)
        registry = build_registry()
        knowledge = KnowledgeService(db, EmbedderRegistry(settings), settings.rag_min_similarity)
        executor = ToolExecutor(registry, db, events, require_separation=settings.approval_require_separation)
        deps = ToolDeps(db, hub, knowledge, SourceService(github), sandbox, github)
        agents = AgentRunner(settings, db, router, executor, events, deps)
        nodes = WorkflowNodes(settings, db, agents, executor, events, deps, knowledge)
        bug_nodes = BugNodes(settings, db, agents, executor, events, deps, knowledge)
        graphs = {
            TicketKind.INCIDENT: build_graph(nodes, settings, db, events, saver),
            TicketKind.BUG: build_bug_graph(bug_nodes, settings, db, events, saver),
        }
        engine = WorkflowEngine(settings, db, events, graphs)
        container = Container(
            settings=settings,
            db=db,
            redis=redis,
            hub=hub,
            llm=router,
            registry=registry,
            events=events,
            knowledge=knowledge,
            executor=executor,
            tool_deps=deps,
            engine=engine,
            workflows=WorkflowService(db, engine, router),
            approvals=ApprovalService(
                db, events, registry, require_separation=settings.approval_require_separation
            ),
            tokens=TokenService(settings, redis),
            limiter=RateLimiter(redis),
            background=background,
        )
        await seed_roles(db)
        if settings.demo_mode:
            await seed_demo(db, settings)
            await seed_projects(db)
        else:
            await seed_first_admin(db, settings)
        await sync_tool_definitions(db, registry)
        await load_integrations(db, hub)
        if start:
            container.in_background(container.prepare_knowledge())
            await engine.start()
        yield container
    finally:
        if engine:
            await engine.stop()
        for task in list(background):
            task.cancel()
        await asyncio.gather(*background, return_exceptions=True)
        if router:
            await router.aclose()
        await sandbox.aclose()
        await github.aclose()
        await pool.close()
        await redis.aclose()
        await db.dispose()
