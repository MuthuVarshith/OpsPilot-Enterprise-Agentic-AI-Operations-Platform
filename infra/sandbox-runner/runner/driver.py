"""Runs inside the throwaway container. Reads a JSON line and a tar archive from stdin, runs pytest, prints JSON.

It is passed to `python -c`, so it must stay a single file that needs only the standard library. The code under test runs
as the same user, so a hostile project could fake its own result. It cannot reach anything outside the container.
"""

import json
import os
import subprocess
import sys
import tarfile
import time

PLUGIN = """
import json, os, sys
import pytest

ROOT, OUT, TRACE = os.environ["OPSPILOT_ROOT"], os.environ["OPSPILOT_OUT"], os.environ["OPSPILOT_TRACE"] == "1"
tests, errors, lines = {}, [], {}
MAX_TESTS, TEXT = 5000, 1500


def inside(path):
    if not os.path.isabs(str(path)):  # "<frozen os>", "<string>"
        return None
    path = os.path.realpath(str(path))
    return os.path.relpath(path, ROOT) if path.startswith(ROOT + os.sep) else None


def describe(item_id, phase, call):
    frames = []
    for entry in call.excinfo.traceback:
        path = inside(entry.path)
        if path:
            try:
                code = str(entry.statement).strip()[:300]
            except Exception:
                code = ""
            frames.append({"path": path, "line": entry.lineno + 1, "function": entry.name[:200], "code": code})
    return {"id": item_id, "phase": phase, "exception": call.excinfo.typename[:200],
            "message": str(call.excinfo.value)[:TEXT], "frames": frames[-20:]}


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    report = (yield).get_result()
    if len(tests) >= MAX_TESTS and item.nodeid not in tests:
        return
    row = tests.setdefault(item.nodeid, {"id": item.nodeid[:500], "outcome": "passed"})
    if report.outcome == "skipped" and row["outcome"] == "passed":
        row["outcome"] = "xfailed" if hasattr(report, "wasxfail") else "skipped"
    elif report.failed and row["outcome"] != "failed":
        row["outcome"] = "failed"
        if call.excinfo is not None:
            row.update(describe(item.nodeid[:500], call.when, call))
        else:
            row.update(phase=call.when, exception="Failed", message=str(report.longrepr)[:TEXT], frames=[])


def pytest_collectreport(report):
    if report.failed and len(errors) < 50:
        errors.append({"id": report.nodeid[:500], "message": str(report.longrepr)[-TEXT:]})


if TRACE:
    mon, TOOL = sys.monitoring, 4
    mon.use_tool_id(TOOL, "opspilot")

    def on_line(code, number):
        path = inside(code.co_filename)
        if path:
            lines.setdefault(path, set()).add(number)
        return mon.DISABLE

    mon.register_callback(TOOL, mon.events.LINE, on_line)

    @pytest.hookimpl(hookwrapper=True)
    def pytest_runtest_call(item):
        mon.restart_events()
        mon.set_events(TOOL, mon.events.LINE)
        try:
            yield
        finally:
            mon.set_events(TOOL, 0)


def pytest_sessionfinish(session, exitstatus):
    with open(OUT, "w") as f:
        json.dump({"tests": list(tests.values()), "collection_errors": errors, "exit_code": int(exitstatus),
                   "lines": {k: sorted(v) for k, v in lines.items()}}, f)
"""


def main():
    config = json.loads(sys.stdin.buffer.readline())
    root, scratch = os.path.realpath(config["root"]), os.path.realpath(config["scratch"])
    with tarfile.open(fileobj=sys.stdin.buffer, mode="r|") as archive:
        archive.extractall(root, filter="data")
    with open(os.path.join(scratch, "opspilot_pytest_plugin.py"), "w") as f:
        f.write(PLUGIN)
    out, log = os.path.join(scratch, "result.json"), os.path.join(scratch, "output.txt")
    paths = [scratch, root, os.path.join(root, "src"), *([config["deps"]] if config["deps"] else [])]
    env = {
        "PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": config["tmp"], "TMPDIR": config["tmp"], "LANG": "C.UTF-8", "TZ": "UTC",
        "PYTHONPATH": os.pathsep.join(paths), "PYTHONDONTWRITEBYTECODE": "1", "PYTHONHASHSEED": "0",
        "OPSPILOT_ROOT": root, "OPSPILOT_OUT": out, "OPSPILOT_TRACE": "1" if config["trace"] else "0",
    }  # fmt: skip
    command = [sys.executable, "-m", "pytest", "-p", "opspilot_pytest_plugin", "-p", "no:cacheprovider", "-o", "addopts=",
               "--rootdir", root, "--continue-on-collection-errors", "--tb=short", "-q", *config["tests"]]  # fmt: skip
    started, timed_out, code = time.monotonic(), False, None
    with open(log, "wb") as sink:
        try:
            code = subprocess.run(
                command, cwd=root, env=env, stdin=subprocess.DEVNULL, stdout=sink, stderr=subprocess.STDOUT,
                timeout=config["timeout"], check=False,
            ).returncode  # fmt: skip
        except subprocess.TimeoutExpired:
            timed_out = True
    result = {"tests": [], "collection_errors": [], "lines": {}, "exit_code": code}
    if os.path.exists(out):
        with open(out) as f:
            result = json.load(f)
    with open(log, "rb") as f:
        f.seek(max(0, os.path.getsize(log) - 12_000))
        result["output"] = f.read().decode("utf-8", "replace")
    result.update(timed_out=timed_out, duration_ms=int((time.monotonic() - started) * 1000))
    sys.stdout.write("\n" + config["marker"] + json.dumps(result) + "\n")


main()
