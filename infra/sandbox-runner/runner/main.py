"""The only part of OpsPilot that may talk to Docker. It accepts code and test names, never an image, a flag or a command."""

from __future__ import annotations

import asyncio
import base64
import binascii
import os
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated, Any

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, field_validator

from runner.engine import REQUIREMENT, DockerEngine, SandboxError

MAX_ARCHIVE = 20_000_000


class RunBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    archive: str = Field(
        max_length=MAX_ARCHIVE * 4 // 3 + 4, description="An uncompressed tar file, as base64"
    )
    requirements: list[Annotated[str, Field(max_length=300)]] = Field(default=[], max_length=200)
    tests: list[Annotated[str, Field(max_length=500)]] = Field(default=[], max_length=50)
    trace: bool = False

    @field_validator("requirements")
    @classmethod
    def _plain_requirements(cls, value: list[str]) -> list[str]:
        for line in value:
            if not REQUIREMENT.fullmatch(line):
                raise ValueError(f"'{line[:80]}' is not a plain package requirement")
        return value

    @field_validator("tests")
    @classmethod
    def _plain_paths(cls, value: list[str]) -> list[str]:
        for path in value:
            if path.startswith(("-", "/")) or ".." in path.split("/"):
                raise ValueError(f"'{path[:80]}' is not a path inside the project")
        return value


def create_app(token: str | None = None, engine: Any = None) -> FastAPI:
    token = token or os.environ["SANDBOX_TOKEN"]
    if len(token) < 12:
        raise RuntimeError("SANDBOX_TOKEN must have at least 12 characters")
    engine = engine or DockerEngine()
    slots = asyncio.Semaphore(int(os.getenv("SANDBOX_PARALLEL", "2")))

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        await engine.start()
        yield

    app = FastAPI(
        title="OpsPilot sandbox runner", lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None
    )

    def guard(authorization: Annotated[str, Header()] = "") -> None:
        if not secrets.compare_digest(authorization.encode(), f"Bearer {token}".encode()):
            raise HTTPException(401, "Wrong or missing token")

    @app.exception_handler(SandboxError)
    async def failed(_: Request, exc: SandboxError) -> JSONResponse:
        return JSONResponse({"code": exc.code, "message": exc.message}, status_code=503)

    @app.get("/healthz")
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    def limits() -> dict[str, Any]:
        x = engine.limits
        return {
            "image": x.image, "memory_mb": x.memory_mb, "cpus": x.cpus, "processes": x.processes, "disk_mb": x.disk_mb,
            "timeout_seconds": x.timeout_seconds, "network": "none", "runtime": x.runtime or "runc",
        }  # fmt: skip

    @app.get("/info", dependencies=[Depends(guard)])
    async def info() -> dict[str, Any]:
        return {"docker": await engine.check(), "limits": limits()}

    @app.post("/runs", dependencies=[Depends(guard)])
    async def run(body: RunBody) -> dict[str, Any]:
        try:
            archive = base64.b64decode(body.archive, validate=True)
        except binascii.Error as exc:
            raise HTTPException(422, "The archive is not valid base64") from exc
        async with slots:
            result = await engine.run(archive, body.requirements, body.tests, body.trace)
        return {**result, "limits": limits()}

    return app
