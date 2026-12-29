"""Runs the sandbox's own driver as a local process, so most tests need no Docker.

Only for the sample project and code written in these tests. The isolation is tested in infra/sandbox-runner.
"""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

import httpx

from app.code.sandbox import SandboxClient
from app.core.config import Settings
from runner.engine import HERE, Limits, SandboxError, parse_result
from runner.main import create_app

TOKEN = "sandbox-token-for-tests"


class LocalEngine:
    limits = Limits()

    def __init__(self) -> None:
        self.down = False
        self.runs: list[dict[str, Any]] = []

    async def start(self) -> None: ...

    async def check(self) -> str:
        if self.down:
            raise SandboxError("docker_error", "Docker is not running")
        return "local process, for tests"

    async def run(
        self, archive: bytes, requirements: list[str], tests: list[str], trace: bool
    ) -> dict[str, Any]:
        await self.check()
        self.runs.append({"requirements": requirements, "tests": tests, "trace": trace})
        return await asyncio.to_thread(self._run, archive, tests, trace)

    @staticmethod
    def _run(archive: bytes, tests: list[str], trace: bool) -> dict[str, Any]:
        with tempfile.TemporaryDirectory() as folder:
            for name in ("work", "scratch", "tmp"):
                Path(folder, name).mkdir()
            config = {
                "root": f"{folder}/work",
                "scratch": f"{folder}/scratch",
                "tmp": f"{folder}/tmp",
                "deps": "",
                "marker": "m:",
                "tests": tests,
                "trace": trace,
                "timeout": 20,
            }
            done = subprocess.run(
                [sys.executable, "-I", str(HERE / "driver.py")],
                input=json.dumps(config).encode() + b"\n" + archive,
                capture_output=True,
                check=False,
            )
            result = parse_result(done.stdout, "m:")
            assert result is not None, done.stderr.decode()
            return result


def local_sandbox(settings: Settings, engine: LocalEngine) -> SandboxClient:
    settings = settings.model_copy(
        update={
            "sandbox_url": "http://sandbox",
            "sandbox_token": type(settings.jwt_secret)(TOKEN),
        }
    )
    return SandboxClient(settings, httpx.ASGITransport(create_app(TOKEN, engine)))
