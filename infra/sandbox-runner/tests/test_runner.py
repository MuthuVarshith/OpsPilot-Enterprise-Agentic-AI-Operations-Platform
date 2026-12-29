"""These tests start real containers. They need Docker, and access to PyPI or SANDBOX_PIP_INDEX_URL for the first run."""

from __future__ import annotations

import asyncio
import base64
import io
import subprocess
import tarfile

import httpx
import pytest

from runner.engine import REQUIREMENT, DockerEngine, Limits, parse_result
from runner.main import create_app

TOKEN = "a-token-for-tests"  # noqa: S105
SHOP = {
    "shop/__init__.py": "",
    "shop/price.py": "def total(amount):\n    if amount > 100:\n        return amount - 10\n    return amount\n",
    "tests/test_price.py": "from shop.price import total\n\n\ndef test_small():\n    assert total(50) == 50\n",
}


def pack(files: dict[str, str]) -> bytes:
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w") as archive:
        for name, text in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(text.encode())
            archive.addfile(info, io.BytesIO(text.encode()))
    return data.getvalue()


@pytest.fixture(scope="session")
async def engine():
    engine = DockerEngine(Limits(timeout_seconds=8, memory_mb=256, processes=64))
    await engine.start()
    return engine


async def run_code(engine, body: str, **files: str):
    """Runs one test function and returns its result row."""
    code = "def test_it():\n" + "\n".join(f"    {line}" for line in body.splitlines())
    result = await engine.run(pack({"test_it.py": code, **files}), [], [], False)
    return result


async def test_reports_results_and_the_lines_that_ran(engine):
    bug = "from shop.price import total\n\n\ndef test_edge():\n    assert total(100) == 90\n"
    files = {**SHOP, "tests/test_bug.py": bug}
    everything = await engine.run(pack(files), [], [], False)
    assert everything["status"] == "failed"
    assert {t["id"]: t["outcome"] for t in everything["tests"]} == {
        "tests/test_bug.py::test_edge": "failed",
        "tests/test_price.py::test_small": "passed",
    }
    one = await engine.run(pack(files), [], ["tests/test_bug.py"], True)
    assert one["lines"]["shop/price.py"] == [2, 4]  # the discount line was not reached
    assert one["tests"][0]["exception"] == "AssertionError"
    assert one["tests"][0]["frames"][-1]["path"] == "tests/test_bug.py"


async def test_a_file_that_cannot_be_imported_is_not_a_failed_test(engine):
    result = await engine.run(pack({"test_x.py": "import does_not_exist\n"}), [], [], False)
    assert result["status"] == "broken" and "does_not_exist" in result["collection_errors"][0]["message"]


async def test_a_dependency_is_installed_once(engine):
    code = "import dateutil\n\n\ndef test_it():\n    assert dateutil.__version__\n"
    wanted = ["python-dateutil==2.9.0.post0"]
    first = await engine.run(pack({"test_x.py": code}), wanted, [], False)
    again = await engine.run(pack({"test_x.py": code}), wanted, [], False)
    assert first["status"] == again["status"] == "passed", first["output"]
    assert again["install_ms"] == 0


async def test_an_unknown_dependency_is_reported(engine):
    result = await engine.run(pack(SHOP), ["opspilot-no-such-package-1234"], [], False)
    assert result["status"] == "install_failed" and "no-such-package" in result["output"]


ESCAPES = {
    "network": "import socket\nsocket.create_connection(('1.1.1.1', 53), 3)",
    "name lookup": "import socket\nsocket.getaddrinfo('pypi.org', 443)",
    "write outside": "open('/etc/opspilot', 'w')",
    "change dependencies": "open('/deps/x', 'w')",
    "become root": "import os\nos.setuid(0)",
    "docker socket": "open('/var/run/docker.sock')",
    "fill the disk": "f = open('/tmp/big', 'wb')\nfor _ in range(400):\n    f.write(bytes(1_000_000))",
}


@pytest.mark.parametrize("body", ESCAPES.values(), ids=ESCAPES.keys())
async def test_code_cannot_get_out(engine, body):
    result = await run_code(engine, body)
    assert result["status"] == "failed", result
    assert result["tests"][0]["exception"] in (
        "OSError", "gaierror", "PermissionError", "FileNotFoundError",
    )  # fmt: skip


async def test_no_setting_of_the_runner_is_visible(engine, monkeypatch):
    monkeypatch.setenv("SANDBOX_TOKEN", TOKEN)
    monkeypatch.setenv("GEMINI_API_KEY", "a-key-that-must-not-leak")
    result = await run_code(
        engine,
        "import os\n"
        "text = str(dict(os.environ)) + open('/proc/1/environ').read()\n"
        "assert 'GEMINI' not in text and 'SANDBOX' not in text and 'token' not in text.lower()\n"
        "assert open('/proc/self/status').read().split('CapEff:')[1].split()[0] == '0' * 16\n"
        "assert os.getuid() == 65534",
    )
    assert result["status"] == "passed", result["output"]


async def test_endless_code_is_stopped(engine):
    result = await run_code(engine, "while True:\n    pass")
    assert result["status"] == "timeout"


async def test_too_much_memory_is_stopped(engine):
    result = await run_code(engine, "x = []\nwhile True:\n    x.append(bytearray(10_000_000))")
    assert result["status"] in ("out_of_memory", "crashed", "no_tests", "broken", "failed"), result
    assert not any(t["outcome"] == "passed" for t in result["tests"])


async def test_a_fork_bomb_is_contained(engine):
    result = await run_code(
        engine,
        "import os, time\nfor _ in range(500):\n    if os.fork() == 0:\n        time.sleep(30)\n        os._exit(0)",
    )
    assert result["status"] != "passed"


def test_nothing_is_left_behind(engine):
    left = subprocess.run(
        ["docker", "ps", "-aq", "--filter", "label=opspilot.sandbox=1"],
        capture_output=True,
        text=True,
        check=True,
    )
    assert left.stdout == ""


@pytest.mark.parametrize(
    "line", ["requests", "requests[socks]>=2,<3", "a==1.0.*", "x>=1; python_version < '3.13'"]
)
def test_plain_requirements_are_accepted(line):
    assert REQUIREMENT.fullmatch(line)


@pytest.mark.parametrize(
    "line",
    [
        "-e .",
        "--index-url http://evil",
        "git+https://x/y",
        "pkg @ https://x/y.whl",
        "./local",
        "../x",
        "a -r b",
        "",
    ],
)
def test_other_requirements_are_refused(line):
    assert not REQUIREMENT.fullmatch(line)


def test_output_without_the_marker_is_not_a_result():
    assert parse_result(b'{"tests": []}', "opspilot-secret:") is None
    assert parse_result(b'\nopspilot-guess:{"tests": []}', "opspilot-secret:") is None


async def test_the_api_takes_no_commands():
    class Never:
        limits = Limits()

        async def run(self, *_):
            raise AssertionError("must not be reached")

    app = create_app(TOKEN, Never())
    good = {"archive": base64.b64encode(pack(SHOP)).decode()}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://runner") as api:
        assert (await api.post("/runs", json=good)).status_code == 401
        assert (
            await api.post("/runs", json=good, headers={"Authorization": "Bearer nope"})
        ).status_code == 401
        api.headers["Authorization"] = f"Bearer {TOKEN}"
        for extra in (
            {"image": "alpine"}, {"command": "sh"}, {"tests": ["--pdb"]}, {"tests": ["../../etc"]}, {"tests": ["/etc"]},
            {"requirements": ["--index-url=http://evil"]}, {"archive": "not base64!"},
        ):  # fmt: skip
            assert (await api.post("/runs", json={**good, **extra})).status_code == 422, extra


async def test_runs_do_not_mix(engine):
    async def one(n: int):
        return await run_code(engine, f"assert {n} == {n}\nopen('/work/mine', 'x').write('{n}')")

    results = await asyncio.gather(*(one(n) for n in range(3)))
    assert [r["status"] for r in results] == ["passed"] * 3
