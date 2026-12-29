"""Bug tickets: reproduce, find the cause, try a fix, ask a person. A model's word never counts as a result."""

from __future__ import annotations

import io
import json
import tarfile
import uuid
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest

from app.code.changes import ChangeError, Edit, apply_edits, check_test, locate, make_diff, test_location
from app.code.github import GitHubClient
from app.code.sandbox import SandboxResult, judge_fix, judge_reproduction
from app.code.source import SAMPLES, Snapshot, SourceError, read_archive, read_folder, relevant_files
from app.container import Container
from app.core.redaction import redact_code
from app.llm.interfaces.types import StructuredResponse
from app.llm.providers.mock import MockProvider
from app.llm.router import LLMRouter
from tests.conftest import Api, make_settings, pending, running, signed_in, until

SHOP = read_folder(SAMPLES / "tidyshop")
PROSE = {
    "title": "Average is wrong for one review",
    "description": "The average rating looks wrong when there is a single review.",
    "steps": "Open a product with one review of 4 stars",
    "expected": "The page shows 4 stars",
    "actual": "It shows something else",
}


async def report(api: Api, **changes: Any) -> dict[str, Any]:
    projects = (await api.ok("GET", "/projects"))["items"]
    project = next(p for p in projects if p["name"] == changes.pop("project", "tidyshop"))
    return await api.ok("POST", "/bugs", json={**PROSE, "project_id": project["id"], **changes})


async def sample(api: Api, name: str) -> dict[str, Any]:
    ticket = next(t for t in (await api.ok("GET", "/bugs/samples"))["items"] if t["id"] == name)
    return await api.ok("POST", "/bugs", json={k: v for k, v in ticket.items() if k not in ("id", "note")})


async def work(api: Api, bug: dict[str, Any], *statuses: str) -> dict[str, Any]:
    started = await api.ok("POST", f"/incidents/{bug['id']}/investigate")
    return await until(
        api, started["workflow_id"], *(statuses or ("waiting_approval", "completed")), seconds=60
    )


# -- the whole way, with the rule engine --------------------------------------------------------------------------


async def test_a_ticket_is_reproduced_fixed_and_approved(tester: Api, approver: Api, container: Container):
    bug = await sample(tester, "discount")
    assert bug["reference"].startswith("BUG-") and bug["project"] == "tidyshop"
    w = await work(tester, bug, "waiting_approval")
    result = w["bug_result"]
    assert result["baseline"]["status"] == "passed" and result["baseline"]["passed"] == 10
    assert result["reproduction"]["verdict"] == "reproduced"
    assert result["reproduction"]["failure"]["exception"] == "AssertionError"
    assert result["reproduction"]["test"]["quote_found"]
    assert result["cause"]["path"] == "tidyshop/pricing.py"
    assert result["cause"]["found"] and result["cause"]["ran"]
    after = result["fix"]["after"]
    assert result["fix"]["ok"] and (after["passed"], after["failed"]) == (10, 0)
    assert "+    if amount >= BULK_DISCOUNT_FROM:" in result["fix"]["diff"]

    request = pending(w)
    assert request["tool_name"] == "open_pull_request" and request["obstacle"]
    await tester.fails(403, "POST", f"/approvals/{request['id']}/approve", json={})
    await approver.ok("POST", f"/approvals/{request['id']}/approve", json={})
    w = await until(tester, w["id"], "completed")
    assert w["outcome"] == "patch_ready"  # the sample project has no repository
    assert w["bug_result"]["delivery"]["kind"] == "patch"
    text = (await tester.get(f"/workflows/{w['id']}/report")).text
    assert "Tests before and after" in text and "```diff" in text
    ticket = await tester.ok("GET", f"/incidents/{bug['id']}")
    assert ticket["status"] == "remediating" and "tested fix is approved" in ticket["resolution"]


async def test_a_crash_is_traced_to_its_line(tester: Api):
    w = await work(tester, await sample(tester, "reviews"), "waiting_approval")
    result = w["bug_result"]
    assert result["reproduction"]["failure"]["exception"] == "ZeroDivisionError"
    assert [x["text"].strip() for x in result["cause"]["lines"] if x["blamed"]] == [
        "return round(total / len(ratings), 1)"
    ]


async def test_a_bug_without_a_fix_ends_with_the_failing_test(tester: Api):
    w = await work(tester, await sample(tester, "pages"), "completed")
    assert w["outcome"] == "no_fix" and not w["approvals"]
    assert w["bug_result"]["reproduction"]["verdict"] == "reproduced"
    assert (await tester.ok("GET", f"/incidents/{w['incident_id']}"))["status"] == "escalated"


async def test_a_wrong_report_is_not_called_a_bug(tester: Api):
    w = await work(tester, await sample(tester, "weekend"), "completed")
    assert w["outcome"] == "not_reproduced" and not w["approvals"]
    assert len(w["bug_result"]["reproduction"]["attempts"]) == 2
    assert (await tester.ok("GET", f"/incidents/{w['incident_id']}"))["status"] == "open"


async def test_a_ticket_without_an_example_asks_the_tester(tester: Api):
    w = await work(tester, await report(tester), "completed")
    assert w["outcome"] == "needs_information"
    comments = await tester.ok("GET", f"/incidents/{w['incident_id']}/comments")
    assert "does not say enough" in comments[-1]["body"]


# -- a model that misbehaves --------------------------------------------------------------------------------------


class Scripted(MockProvider):
    """Gives the answers it was told to give, in order."""

    def __init__(self, *answers: dict[str, Any]) -> None:
        self.answers, self.prompts = list(answers), []

    async def generate_structured(self, request, schema):  # type: ignore[no-untyped-def]
        self.prompts.append(request.messages[-1].content)
        data = schema.model_validate(self.answers.pop(0))
        return StructuredResponse(data, self._reply(request, data.model_dump_json()))


def a_test(code: str, quote: str | None = "The page shows 4 stars", **changes: Any) -> dict[str, Any]:
    return {
        "understanding": "u", "expected_quote": quote, "test_code": code, "not_enough_information": None, **changes,
    }  # fmt: skip


def a_fix(
    *edits: tuple[str, str, str], path: str = "tidyshop/reviews.py", faulty: str = ""
) -> dict[str, Any]:
    return {
        "cause": "c", "path": path, "faulty_code": faulty, "explanation": "e", "risk": "r",
        "edits": [{"path": p, "old": o, "new": n} for p, o, n in edits],
    }  # fmt: skip


EMPTY = (
    "from tidyshop.reviews import average_rating\n\n\ndef test_it():\n    assert average_rating([]) == 0\n"
)
LINE = "    return round(total / len(ratings), 1)"
GOOD = a_fix(("tidyshop/reviews.py", LINE, f"    if not ratings:\n        return 0\n{LINE}"), faulty=LINE)


@pytest.fixture
async def scripted(database: None, lab_app: Any) -> AsyncIterator[Any]:
    """Starts a server whose model gives fixed answers, and a signed-in tester."""
    open_: list[Any] = []

    async def start(*answers: dict[str, Any], **changes: Any) -> tuple[Api, Scripted, Container]:
        model = Scripted(*answers)
        context = running(lab_app, llm=LLMRouter(model), **changes)
        container = await context.__aenter__()
        open_.append(context)
        return await signed_in(container, "tester"), model, container

    yield start
    for context in open_:
        await context.__aexit__(None, None, None)


async def test_broken_tests_are_sent_back_and_do_not_count(scripted):
    tester, model, _ = await scripted(
        a_test("def test_it(:\n"),
        a_test("def test_it():\n    assert False\n"),  # fails without running any project code
        a_test(
            "from tidyshop.reviews import average_rating\n\n\ndef test_it():\n    average_rating(1, 2, 3)\n"
        ),
    )
    w = await work(tester, await report(tester), "completed")
    assert w["outcome"] == "test_failed"
    assert [a["verdict"] for a in w["bug_result"]["reproduction"]["attempts"]] == ["bad_test"] * 3
    assert "not valid Python" in model.prompts[1]
    assert "without running any code of the project" in model.prompts[2]


async def test_bad_fixes_are_turned_down_until_one_passes(scripted):
    tester, model, _ = await scripted(
        a_test(EMPTY, quote="Products need at least one star"),
        a_fix(("tests/test_shop.py", "4.3", "4.4")),  # changes a test
        a_fix(("tidyshop/reviews.py", LINE, "    return 0")),  # breaks what worked
        GOOD,
    )
    w = await work(tester, await report(tester), "waiting_approval")
    fix = w["bug_result"]["fix"]
    assert [a["ok"] for a in fix["attempts"]] == [False, False, True]
    assert fix["attempts"][0]["ref"] is None  # refused before anything ran
    assert "must change the code and not the tests" in model.prompts[2]
    assert "breaks tests that passed before" in model.prompts[3]
    # The approver is told that the ticket does not contain the expectation in these words.
    assert any("agent's reading" in x for x in w["bug_result"]["warnings"])


async def test_a_passing_test_counts_even_if_the_model_then_gives_up(scripted):
    passing = EMPTY.replace("[]) == 0", "[4]) == 4")
    gives_up = {**a_test(""), "test_code": None, "not_enough_information": "The ticket contradicts itself"}
    tester, _, _ = await scripted(a_test(passing), gives_up)
    w = await work(tester, await report(tester), "completed")
    assert w["outcome"] == "not_reproduced"
    assert "already does what the test expects" in w["bug_result"]["detail"]


async def test_a_fix_that_never_works_is_not_offered(scripted):
    useless = a_fix(("tidyshop/reviews.py", '"""The average with one decimal."""', '"""The average."""'))
    tester, _, _ = await scripted(a_test(EMPTY), useless, useless, useless)
    w = await work(tester, await report(tester), "completed")
    assert w["outcome"] == "no_fix" and not w["approvals"] and not w["plans"]


async def test_an_unstable_failure_proves_nothing(scripted):
    tester, model, container = await scripted(a_test(EMPTY), a_test(EMPTY), a_test(EMPTY))
    engine = container.sandbox_engine
    run, count = engine.run, 0

    async def unstable(archive, requirements, tests, trace):
        nonlocal count
        result = await run(archive, requirements, tests, trace)
        if tests:  # a run of the new test alone
            count += 1
            if count % 2 == 0:
                result["tests"][0]["exception"] = "TimeoutError"
        return result

    engine.run = unstable
    w = await work(tester, await report(tester), "completed")
    assert w["outcome"] == "test_failed" and count == 6
    assert "does not fail the same way every time" in model.prompts[1]


async def test_a_sandbox_that_is_down_pauses_the_run(scripted):
    tester, _, container = await scripted(a_test(EMPTY), GOOD)
    container.sandbox_engine.down = True
    assert (await tester.ok("GET", "/sandbox"))["ready"] is False
    bug = await report(tester)
    w = await work(tester, bug, "paused")
    assert "Docker is not running" in w["status_reason"]
    container.sandbox_engine.down = False
    await tester.ok("POST", f"/workflows/{w['id']}/resume")
    w = await until(tester, w["id"], "waiting_approval", seconds=60)
    assert w["bug_result"]["fix"]["ok"]


# -- GitHub ------------------------------------------------------------------------------------------------------


def tarball(files: dict[str, str], top: str = "owner-repo-abc") -> bytes:
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w:gz") as archive:
        for name, text in files.items():
            info = tarfile.TarInfo(f"{top}/{name}")
            info.size = len(text.encode())
            archive.addfile(info, io.BytesIO(text.encode()))
        link = tarfile.TarInfo(f"{top}/passwd")
        link.type, link.linkname = tarfile.SYMTYPE, "/etc/passwd"
        archive.addfile(link)
    return data.getvalue()


class FakeGitHub:
    commit = "a" * 40

    def __init__(self, prefix: str = "") -> None:
        self.calls: list[tuple[str, str, Any]] = []
        self.files = {f"{prefix}{p}": SHOP.text(p) or "" for p in SHOP.files}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path, method = request.url.path.removeprefix("/repos/owner/repo"), request.method
        self.calls.append((method, path, json.loads(request.content) if request.content else None))
        if path == "/commits/main":
            return httpx.Response(200, json={"sha": self.commit})
        if path == f"/tarball/{self.commit}":
            return httpx.Response(200, content=tarball(self.files))
        return httpx.Response(
            200,
            json={
                f"/git/commits/{self.commit}": {"tree": {"sha": "basetree"}},
                "/git/trees": {"sha": "newtree"},
                "/git/commits": {"sha": "newcommit"},
                "/git/refs": {},
                "/pulls": {"html_url": "https://github.com/owner/repo/pull/7", "number": 7},
            }[path],
        )


@pytest.mark.parametrize("token", ["token-for-tests", None])
async def test_an_approved_fix_becomes_a_pull_request(scripted, token):
    server = FakeGitHub("shop/")
    github = GitHubClient(make_settings(github_token=token), httpx.MockTransport(server))
    tester, _, container = await scripted(a_test(EMPTY), GOOD, github=github)
    admin, approver = await signed_in(container, "admin"), await signed_in(container, "approver")
    name = f"shop {uuid.uuid4().hex[:6]}"
    project = {"name": name, "description": "d", "repository": "owner/repo", "subdirectory": "shop"}
    await tester.fails(403, "POST", "/projects", json=project)
    assert (await admin.ok("POST", "/projects", json=project))["opens_pull_requests"] is (token is not None)

    w = await work(
        tester, await report(tester, project=name, title="Ask @someone about #12"), "waiting_approval"
    )
    assert not [c for c in server.calls if c[0] == "POST"]  # nothing is written before the approval
    await approver.ok("POST", f"/approvals/{pending(w)['id']}/approve", json={})
    w = await until(tester, w["id"], "completed")
    writes = {path: body for method, path, body in server.calls if method == "POST"}
    if token is None:
        assert w["outcome"] == "patch_ready" and not writes
        return
    assert w["outcome"] == "pull_request_opened"
    assert w["bug_result"]["delivery"]["url"].endswith("/pull/7")
    assert writes["/git/trees"]["base_tree"] == "basetree"
    changed = {x["path"]: x["content"] for x in writes["/git/trees"]["tree"]}
    assert set(changed) == {
        "shop/tidyshop/reviews.py",
        w["bug_result"]["reproduction"]["test"]["path"].join(["shop/", ""]),
    }
    assert writes["/git/commits"]["parents"] == [server.commit]  # exactly the commit that was tested
    assert writes["/pulls"]["base"] == "main"
    assert "@someone" not in writes["/pulls"]["title"] + writes["/pulls"]["body"]
    assert not [c for c in server.calls if "merge" in c[1]]


async def test_a_repository_that_is_missing_is_reported(scripted):
    github = GitHubClient(
        make_settings(), httpx.MockTransport(lambda _: httpx.Response(404, json={"message": "Not Found"}))
    )
    tester, _, container = await scripted(github=github)
    admin = await signed_in(container, "admin")
    name = f"gone {uuid.uuid4().hex[:6]}"
    await admin.ok("POST", "/projects", json={"name": name, "description": "d", "repository": "owner/gone"})
    w = await work(tester, await report(tester, project=name), "completed")
    assert w["outcome"] == "code_not_runnable" and "404" in w["bug_result"]["detail"]


# -- permissions and input ---------------------------------------------------------------------------------------


async def test_who_may_do_what(viewer: Api, tester: Api, operator: Api, admin: Api):
    project = next(p for p in (await viewer.ok("GET", "/projects"))["items"] if p["source"] != "github")
    body = {**PROSE, "project_id": project["id"]}
    await viewer.fails(403, "POST", "/bugs", json=body)
    new = {"name": "x", "description": "d", "repository": "a/b"}
    for api in (viewer, tester, operator):
        await api.fails(403, "POST", "/projects", json=new)
    await admin.fails(409, "PUT", f"/projects/{project['id']}", json=new)  # the sample stays as it is
    for bad in ("https://github.com/a/b", "a/../b", "a", "a/..", "a/b?x=1"):
        await admin.fails(422, "POST", "/projects", json={**new, "repository": bad})
    for bad in ("../x", "a/../../b", "a//b"):
        await admin.fails(422, "POST", "/projects", json={**new, "branch": bad})
    await tester.fails(404, "POST", "/bugs", json={**body, "project_id": str(uuid.uuid4())})


async def test_tickets_are_listed_by_kind(tester: Api):
    bug = await report(tester)
    number = bug["reference"].removeprefix("BUG-")
    bugs = await tester.ok("GET", f"/incidents?kind=bug&q={bug['reference']}")
    assert [b["reference"] for b in bugs["items"]] == [f"BUG-{number}"]
    assert (await tester.ok("GET", f"/incidents?kind=incident&q={bug['reference']}"))["total"] == 0


async def test_a_pull_request_needs_an_approval(container: Container, admin: Api):
    error = await admin.fails(403, "POST", "/tools/open_pull_request/run", json={"arguments": {}})
    assert error["code"] == "approval_required"
    assert "open_pull_request" not in {t.name for t in container.registry.actions()}


# -- the checks by themselves ------------------------------------------------------------------------------------


def snapshot(**files: str) -> Snapshot:
    return Snapshot("0" * 40, {k.replace("__", "/") + ".py": v.encode() for k, v in files.items()})


def test_archives_are_read_without_links_secrets_or_other_folders():
    found = read_archive(
        tarball(
            {
                "app/a.py": "1",
                "app/.env": "KEY=1",
                "app/x.pem": "k",
                "app/node_modules/b.py": "2",
                "c.py": "3",
            }
        ),
        "c" * 40,
        "app",
    )
    assert set(found.files) == {"a.py"}


@pytest.mark.parametrize(
    "line", ["-r other.txt", "--index-url http://x", "git+https://x/y", "a @ https://x/a.whl", "./a"]
)
def test_only_named_packages_are_installed(line: str):
    s = Snapshot("0" * 40, {"requirements.txt": f"requests>=2  # http\n{line}\n".encode()})
    with pytest.raises(SourceError):
        s.requirements()
    s.files["requirements.txt"] = b"# all\nrequests>=2  # http\n\n"
    assert s.requirements() == ["requests>=2"]
    del s.files["requirements.txt"]
    s.files["pyproject.toml"] = b'[project]\nname = "x"\ndependencies = ["httpx"]\n'
    assert s.requirements() == ["httpx"]


@pytest.mark.parametrize(
    ("edits", "message"),
    [
        ([], "No edit"),
        ([("gone.py", "x", "y")], "no file"),
        ([("tests/test_a.py", "x", "y")], "is a test"),
        ([("a.py", "x = 1", "y")], "appears 2 times"),
        ([("a.py", "z", "y")], "appears 0 times"),
        ([("a.py", "def f():", "def f(:")], "valid Python"),
        ([("a.py", "def f():", "def f():" + "\n    pass" * 100)], "limit is 80"),
        ([("a.py", "def f():", "def f():")], "does not change"),
    ],
)
def test_edits_that_are_refused(edits, message):
    s = snapshot(a="x = 1\nx = 1\n\n\ndef f():\n    return 1\n", tests__test_a="x\n")
    with pytest.raises(ChangeError, match=message):
        apply_edits(s, [Edit(path=p, old=o, new=n) for p, o, n in edits])


def test_windows_line_ends_survive():
    s = snapshot(a="def f():\r\n    return 1\r\n")
    changed = apply_edits(s, [Edit(path="a.py", old="def f():\n    return 1", new="def f():\n    return 2")])
    assert changed["a.py"] == "def f():\r\n    return 2\r\n"
    assert "+    return 2" in make_diff(s, changed)


def test_blamed_code_is_looked_up():
    s = snapshot(a="def f(x):\n    if x > 1:\n        return 2\n    return 3\n")
    there = locate(s, "a.py", "if x > 1:", {"a.py": [2, 4]})
    assert (there["found"], there["ran"], there["start"]) == (True, True, 2)
    assert not locate(s, "a.py", "return 2", {"a.py": [2, 4]})["ran"]
    assert not locate(s, "a.py", "if x > 5:", {"a.py": [2]})["found"]
    assert not locate(s, "b.py", "if x > 1:", {})["found"]


def test_new_tests_go_next_to_the_old_ones():
    assert test_location(SHOP, 12) == "tests/test_bug_12.py"
    assert test_location(snapshot(a="1", tests__test_bug_12=""), 12) == "tests/test_bug_12_again.py"
    assert test_location(snapshot(a="1", pkg__tests__test_a=""), 12) == "pkg/tests/test_bug_12.py"
    with pytest.raises(ChangeError):
        check_test("def helper():\n    pass\n")


def result(status: str = "failed", **changes: Any) -> SandboxResult:
    return SandboxResult.model_validate({"status": status, "lines": {"a.py": [1]}, **changes})


def row(id_: str = "t.py::t", outcome: str = "failed", **changes: Any) -> dict[str, Any]:
    return {
        "id": id_,
        "outcome": outcome,
        "phase": "call",
        "exception": "AssertionError",
        "message": "m",
        **changes,
    }


@pytest.mark.parametrize(
    ("run", "verdict"),
    [
        (result(tests=[row()]), "reproduced"),
        (result(tests=[row(exception="TypeError", frames=[{"path": "a.py", "line": 1, "function": "f"}])]), "reproduced"),
        (result(tests=[row(exception="TypeError", frames=[{"path": "tests/test_a.py", "line": 1, "function": "f"}])]), "bad_test"),
        (result(tests=[row(phase="setup")]), "bad_test"),
        (result(tests=[row()], lines={}), "bad_test"),
        (result("passed", tests=[row(outcome="passed")]), "not_reproduced"),
        (result("passed", tests=[row(outcome="skipped")]), "bad_test"),
        (result("broken", collection_errors=[{"id": "x", "message": "ImportError"}]), "bad_test"),
        (result("timeout"), "bad_test"),
        (result("out_of_memory"), "no_result"),
    ],
)  # fmt: skip
def test_what_a_run_proves(run, verdict):
    assert judge_reproduction(run)[0] == verdict


def test_a_fix_must_keep_every_passing_test():
    before = result(tests=[row("a", "passed"), row("b", "passed"), row("c", "failed")])
    new = row("new.py::t", "passed")
    assert judge_fix(before, result(tests=[row("a", "passed"), row("b", "passed"), row("c"), new]), "new.py")[
        0
    ]
    assert not judge_fix(before, result(tests=[row("a", "passed"), new]), "new.py")[0]  # b disappeared
    assert not judge_fix(before, result(tests=[row("a", "passed"), row("b", "skipped"), new]), "new.py")[0]
    assert not judge_fix(before, result(tests=[row("a", "passed"), row("b", "passed")]), "new.py")[0]
    assert not judge_fix(before, result("timeout"), "new.py")[0]


def test_files_are_ranked_and_cut_to_the_budget():
    question = "The bulk discount on an order total is missing"
    shown, left = relevant_files(SHOP, question)
    assert next(iter(shown)) == "tidyshop/pricing.py" and not left
    size = len(SHOP.text("tidyshop/pricing.py") or "")
    shown, left = relevant_files(SHOP, question, budget=size)
    assert set(shown) == {"tidyshop/pricing.py"} and "tidyshop/reviews.py" in left
    assert (
        next(iter(relevant_files(SHOP, question, first=["tidyshop/reviews.py"])[0])) == "tidyshop/reviews.py"
    )


def test_code_keeps_its_names_but_loses_credentials():
    code = 'token = read_token()\nkey = "AKIAABCDEFGHIJKLMNOP"\n'
    assert redact_code(code) == 'token = read_token()\nkey = "[redacted]"\n'
