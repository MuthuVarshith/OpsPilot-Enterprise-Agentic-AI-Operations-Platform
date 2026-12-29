"""Turns one request into two containers: one that installs dependencies, one that runs the tests without a network."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import re
import secrets
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

log = logging.getLogger("sandbox")
HERE = Path(__file__).parent
LABEL = "opspilot.sandbox=1"
INSTALL_NETWORK = "opspilot-sandbox-install"
MAX_OUTPUT = 4_000_000
# A name, optional extras, version limits and an environment marker. No paths, no URLs, no pip options.
REQUIREMENT = re.compile(
    r"[A-Za-z0-9][A-Za-z0-9._-]*(\[[A-Za-z0-9._, -]+\])?\s*([<>=!~]=?=?\s*[A-Za-z0-9.*+!_-]+\s*,?\s*)*"
    r"(;\s*[A-Za-z0-9_.'\"<>=!~ ()-]+)?"
)


class SandboxError(Exception):
    """The sandbox itself could not do its work. Says nothing about the code under test."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code, self.message = code, message


@dataclass(frozen=True)
class Limits:
    image: str = os.getenv("SANDBOX_IMAGE", "python:3.12-slim")
    memory_mb: int = int(os.getenv("SANDBOX_MEMORY_MB", "512"))
    cpus: float = float(os.getenv("SANDBOX_CPUS", "1"))
    processes: int = int(os.getenv("SANDBOX_PROCESSES", "128"))
    disk_mb: int = int(os.getenv("SANDBOX_DISK_MB", "128"))
    timeout_seconds: int = int(os.getenv("SANDBOX_TIMEOUT_SECONDS", "60"))
    install_timeout_seconds: int = int(os.getenv("SANDBOX_INSTALL_TIMEOUT_SECONDS", "240"))
    pytest: str = os.getenv("SANDBOX_PYTEST", "pytest>=8,<10")
    runtime: str = os.getenv("SANDBOX_RUNTIME", "")  # "runsc" adds gVisor, if it is installed on the host
    pip_index_url: str = os.getenv("SANDBOX_PIP_INDEX_URL", "")
    keep_volumes: int = int(os.getenv("SANDBOX_KEEP_VOLUMES", "20"))


def container_flags(name: str, limits: Limits, *, user: str, network: str) -> list[str]:
    """What every container gets. Nothing from the host is mounted and no setting of the runner is passed on."""
    return [
        "run", "--rm", "-i", "--name", name, "--label", LABEL, "--pull", "never", "--log-driver", "none",
        "--network", network, "--user", user, "--hostname", "sandbox",
        "--read-only", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
        "--memory", f"{limits.memory_mb}m", "--memory-swap", f"{limits.memory_mb}m", "--cpus", str(limits.cpus),
        "--pids-limit", str(limits.processes), "--ulimit", "nofile=1024:1024", "--ulimit", "core=0:0",
        *(["--runtime", limits.runtime] if limits.runtime else []),
    ]  # fmt: skip


@dataclass
class DockerEngine:
    limits: Limits = field(default_factory=Limits)
    _locks: dict[str, asyncio.Lock] = field(default_factory=dict)
    _ready: set[str] = field(default_factory=set)

    async def _docker(self, *args: str, timeout: float = 30, check: bool = True) -> str:
        process = await asyncio.create_subprocess_exec(
            "docker", *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
        )
        try:
            out, err = await asyncio.wait_for(process.communicate(), timeout)
        except TimeoutError as exc:
            process.kill()
            raise SandboxError(
                "docker_timeout", f"docker {args[0]} took longer than {timeout:g} seconds"
            ) from exc
        if check and process.returncode:
            raise SandboxError(
                "docker_error", f"docker {args[0]} failed: {err.decode(errors='replace')[-500:]}"
            )
        return out.decode(errors="replace").strip()

    async def start(self) -> None:
        """Remove what an earlier process left running, and get the image and the network."""
        left = await self._docker("ps", "-aq", "--filter", f"label={LABEL}")
        if left:
            await self._docker("rm", "-f", *left.split(), check=False)
        if not await self._docker("images", "-q", self.limits.image):
            await self._docker("pull", "-q", self.limits.image, timeout=600)
        if not await self._docker("network", "ls", "-q", "--filter", f"name=^{INSTALL_NETWORK}$"):
            # Its own network, so an installing container is not next to the database or to other containers.
            await self._docker(
                "network", "create", "--label", LABEL, "-o", "com.docker.network.bridge.enable_icc=false", INSTALL_NETWORK
            )  # fmt: skip

    async def check(self) -> str:
        return await self._docker("version", "--format", "{{.Server.Version}}")

    async def run(
        self, archive: bytes, requirements: list[str], tests: list[str], trace: bool
    ) -> dict[str, Any]:
        volume, install_ms, install_error = await self._install(requirements)
        if install_error:
            return {**_empty("install_failed"), "output": install_error, "install_ms": install_ms}
        limits, marker = self.limits, f"opspilot-{secrets.token_hex(16)}:"
        name = f"opspilot-run-{secrets.token_hex(6)}"
        config = {
            "root": "/work", "scratch": "/scratch", "tmp": "/tmp", "deps": "/deps", "marker": marker, "tests": tests, "trace": trace,
            "timeout": limits.timeout_seconds,
        }  # fmt: skip
        mount = f"rw,nosuid,nodev,mode=1777,size={limits.disk_mb}m"
        command = [
            *container_flags(name, limits, user="65534:65534", network="none"),
            "--tmpfs", f"/work:{mount}", "--tmpfs", f"/tmp:{mount}", "--tmpfs", f"/scratch:{mount}", "--shm-size", "16m", "--workdir", "/work",
            "--volume", f"{volume}:/deps:ro",
            limits.image, "python", "-I", "-c", (HERE / "driver.py").read_text(),
        ]  # fmt: skip
        started = time.monotonic()
        code, out, err = await self._attached(
            name, command, json.dumps(config).encode() + b"\n" + archive, limits.timeout_seconds + 20
        )
        result = parse_result(out, marker)
        if result is None:
            if code in (125, 126, 127):  # Docker could not start the container
                raise SandboxError("container_failed", err[-500:])
            status = "out_of_memory" if code == 137 else "timeout" if code is None else "crashed"
            result = {**_empty(status), "output": err[-4000:]}
        result["install_ms"] = install_ms
        result["container_ms"] = int((time.monotonic() - started) * 1000)
        return result

    async def _install(self, requirements: list[str]) -> tuple[str, int, str | None]:
        """Dependencies go to a volume that is reused while the list stays the same. Tests can only read it."""
        limits, wanted = self.limits, sorted({limits_pytest(requirements, self.limits.pytest), *requirements})
        key = hashlib.sha256(json.dumps([limits.image, wanted]).encode()).hexdigest()[:20]
        volume = f"opspilot-deps-{key}"
        async with self._locks.setdefault(key, asyncio.Lock()):
            if key in self._ready and await self._docker(
                "volume", "ls", "-q", "--filter", f"name=^{volume}$"
            ):
                return volume, 0, None
            await self._docker("volume", "create", "--label", LABEL, volume)
            name = f"opspilot-install-{secrets.token_hex(6)}"
            index = []
            if limits.pip_index_url:
                index = ["--index-url", limits.pip_index_url]
                if limits.pip_index_url.startswith("http://"):
                    index += ["--trusted-host", limits.pip_index_url.split("/")[2].split(":")[0]]
            command = [
                *container_flags(name, limits, user="0:0", network=INSTALL_NETWORK),
                "--tmpfs", f"/tmp:rw,nosuid,nodev,mode=1777,size={limits.memory_mb}m",
                "--volume", f"{volume}:/deps",
                limits.image, "python", "-I", "-c", (HERE / "install.py").read_text(), *index, "--", *wanted,
            ]  # fmt: skip
            started = time.monotonic()
            code, _, err = await self._attached(name, command, b"", limits.install_timeout_seconds)
            took = int((time.monotonic() - started) * 1000)
            if code != 0:
                await self._docker("volume", "rm", "-f", volume, check=False)
                return volume, took, err[-4000:] or "Installing the dependencies took too long"
            self._ready.add(key)
            await self._forget_old_volumes(volume)
            return volume, took, None

    async def _forget_old_volumes(self, current: str) -> None:
        names = (await self._docker("volume", "ls", "-q", "--filter", f"label={LABEL}")).split()
        if len(names) > self.limits.keep_volumes:
            rows = json.loads(await self._docker("volume", "inspect", *names))
            rows.sort(key=lambda r: r["CreatedAt"])
            for row in rows[: len(names) - self.limits.keep_volumes]:
                if row["Name"] != current:  # a volume in use is refused by Docker, which is fine
                    await self._docker("volume", "rm", row["Name"], check=False)

    async def _attached(
        self, name: str, command: list[str], stdin: bytes, timeout: float
    ) -> tuple[int | None, bytes, str]:
        """Exit code, stdout and stderr. The exit code is None when the time or the output limit was reached."""
        process = await asyncio.create_subprocess_exec(
            "docker", *command,
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
        )  # fmt: skip
        assert process.stdin and process.stdout and process.stderr

        async def feed(pipe: asyncio.StreamWriter) -> None:
            try:
                pipe.write(stdin)
                await pipe.drain()
                pipe.close()
            except (BrokenPipeError, ConnectionResetError):
                pass  # the container ended early, its exit code says why

        async def read(pipe: asyncio.StreamReader) -> bytes:
            data = bytearray()
            while chunk := await pipe.read(65536):
                data += chunk
                if len(data) > MAX_OUTPUT:
                    raise TimeoutError
            return bytes(data)

        try:
            async with asyncio.timeout(timeout):
                async with asyncio.TaskGroup() as group:
                    group.create_task(feed(process.stdin))
                    out, err = (
                        group.create_task(read(process.stdout)),
                        group.create_task(read(process.stderr)),
                    )
                code: int | None = await process.wait()
            return code, out.result(), err.result().decode(errors="replace")
        except (TimeoutError, ExceptionGroup):
            return None, b"", ""
        finally:
            if process.returncode is None:
                await asyncio.shield(self._docker("rm", "-f", name, check=False))
                if process.returncode is None:
                    process.kill()
                await process.wait()


def limits_pytest(requirements: list[str], default: str) -> str:
    """The project's own pytest version wins over the default one."""
    own = [r for r in requirements if re.match(r"pytest\s*([<>=!~\[;]|$)", r)]
    return own[0] if own else default


def _empty(status: str) -> dict[str, Any]:
    return {
        "status": status, "tests": [], "collection_errors": [], "lines": {}, "exit_code": None, "output": "",
        "duration_ms": 0,
    }  # fmt: skip


def parse_result(out: bytes, marker: str) -> dict[str, Any] | None:
    _, found, tail = out.rpartition(b"\n" + marker.encode())
    if not found:
        return None
    try:
        result = json.loads(tail)
        broken = result["collection_errors"] or result["exit_code"] not in (0, 1, 5)
        failed = any(t["outcome"] == "failed" for t in result["tests"])
        timed_out = result.pop("timed_out")
        result["status"] = (
            "timeout" if timed_out else "failed" if failed else "broken" if broken
            else "passed" if result["tests"] else "no_tests"
        )  # fmt: skip
        return result
    except (ValueError, KeyError, TypeError):
        return None
