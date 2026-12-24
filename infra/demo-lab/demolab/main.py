"""HTTP surface of the demo lab. Every response says that the data is simulated."""

from __future__ import annotations

import asyncio
import os
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from typing import Any

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse, PlainTextResponse
from pydantic import BaseModel, Field

from demolab.engine import SCENARIOS, Lab, LabError
from demolab.loki import forward


class ActionBody(BaseModel):
    actor: str = Field(min_length=1, max_length=200)


class ScaleBody(ActionBody):
    replicas: int


class RollbackBody(ActionBody):
    target_version: str | None = None


class ConfigBody(ActionBody):
    key: str
    value: str | int | float | bool


def create_app(token: str | None = None) -> FastAPI:
    lab = Lab(seed=int(os.getenv("LAB_SEED", "7")))
    expected = token if token is not None else os.getenv("LAB_TOKEN", "demo-lab-token")

    def guard(authorization: str = Header(default="")) -> None:
        if not secrets.compare_digest(authorization.encode(), f"Bearer {expected}".encode()):
            raise HTTPException(401, "Missing or wrong lab token")

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        url = os.getenv("LOKI_PUSH_URL")
        task = asyncio.create_task(forward(lab, url)) if url else None
        yield
        if task:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    app = FastAPI(
        title="OpsPilot demo lab",
        description="Simulated service estate. Not a real environment.",
        lifespan=lifespan,
    )
    app.state.lab = lab
    secured = [Depends(guard)]

    @app.exception_handler(LabError)
    async def lab_error(_: Request, exc: LabError) -> JSONResponse:
        return JSONResponse({"code": exc.code, "message": exc.message}, status_code=exc.status)

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok", "environment": "simulated"}

    @app.get("/scenarios", dependencies=secured)
    def scenarios() -> dict[str, Any]:
        return {"items": [{"id": k, **v} for k, v in SCENARIOS.items()], "active": list(lab.active_scenarios)}

    @app.post("/scenarios/{scenario}/start", dependencies=secured)
    def start(scenario: str) -> dict[str, Any]:
        return lab.start_scenario(scenario)

    @app.post("/reset", dependencies=secured)
    def reset() -> dict[str, str]:
        lab.reset()
        return {"status": "reset"}

    @app.get("/services", dependencies=secured)
    def services() -> dict[str, Any]:
        return {"items": [lab.status(n) for n in lab.services]}

    @app.get("/services/{name}", dependencies=secured)
    def status(name: str) -> dict[str, Any]:
        return lab.status(name)

    @app.get("/services/{name}/health", dependencies=secured)
    def health(name: str) -> dict[str, Any]:
        return lab.health(name)

    @app.get("/services/{name}/metrics", dependencies=secured)
    def metrics(name: str, minutes: int = Query(30, ge=1, le=60)) -> dict[str, Any]:
        return lab.query_metrics(name, minutes)

    @app.get("/services/{name}/deployments", dependencies=secured)
    def deployments(name: str) -> dict[str, Any]:
        return lab.deployments(name)

    @app.get("/services/{name}/config", dependencies=secured)
    def config(name: str) -> dict[str, Any]:
        return lab.config(name)

    @app.get("/services/{name}/containers", dependencies=secured)
    def containers(name: str) -> dict[str, Any]:
        return lab.containers(name)

    @app.get("/logs", dependencies=secured)
    def logs(
        service: str | None = None,
        level: str | None = Query(None, pattern="^(INFO|WARNING|ERROR)$"),
        contains: str | None = Query(None, max_length=200),
        minutes: int = Query(30, ge=1, le=60),
        limit: int = Query(50, ge=1, le=1000),
    ) -> dict[str, Any]:
        return lab.search_logs(service, level, contains, minutes, limit)

    @app.post("/services/{name}/actions/restart", dependencies=secured)
    def restart(name: str, body: ActionBody) -> dict[str, Any]:
        return lab.restart(name, body.actor)

    @app.post("/services/{name}/actions/rollback", dependencies=secured)
    def rollback(name: str, body: RollbackBody) -> dict[str, Any]:
        return lab.rollback(name, body.actor, body.target_version)

    @app.post("/services/{name}/actions/scale", dependencies=secured)
    def scale(name: str, body: ScaleBody) -> dict[str, Any]:
        return lab.scale(name, body.replicas, body.actor)

    @app.post("/services/{name}/actions/config", dependencies=secured)
    def update_config(name: str, body: ConfigBody) -> dict[str, Any]:
        return lab.update_config(name, body.key, body.value, body.actor)

    @app.get("/metrics", response_class=PlainTextResponse)
    def prometheus() -> str:
        """Prometheus exposition, so the live Prometheus adapter can be tried against the lab."""
        lines: list[str] = []
        for name in lab.services:
            point = lab.query_metrics(name, 1)["points"][-1]
            for key, value in point.items():
                if key != "timestamp":
                    lines.append(f'opslab_{key}{{service="{name}"}} {value}')
        return "\n".join(sorted(lines)) + "\n"

    return app


app = create_app()
