"""The steps for a bug ticket: run the code, make the bug happen, find the lines, try a fix, ask a person.

A model writes the test and the edit. Whether the bug was reproduced and whether the fix works is decided by what the
sandbox measured.
"""

from __future__ import annotations

import re
import uuid
from operator import add
from typing import Annotated, Any, Literal, TypedDict

from sqlalchemy import delete, update

from app.agents.agents import AGENTS
from app.agents.code_agents import FixAgent, ReproductionAgent
from app.code.changes import ChangeError, Edit, apply_edits, check_test, locate, make_diff, test_location
from app.code.sandbox import SandboxResult, judge_fix, judge_reproduction, same_failure
from app.code.source import Snapshot, relevant_files
from app.core.errors import AppError, DependencyUnavailableError, IntegrationError
from app.core.redaction import redact_code
from app.models import CodeProject, RemediationPlan, Workflow
from app.models.enums import IncidentStatus, PlanStatus, Risk
from app.orchestration.bug_report import build_bug_report, build_pull_request
from app.orchestration.nodes import WorkflowNodes
from app.tools.code import PullRequestInput

BugOutcome = Literal[
    "pull_request_opened", "patch_ready", "not_reproduced", "needs_information", "test_failed", "no_fix",
    "code_not_runnable", "rejected", "expired", "execution_failed",
]  # fmt: skip

# The sandbox or GitHub is down or not set up. Someone can repair that and resume, so the run pauses instead of failing.
REPAIRABLE = {"timeout", "unreachable", "integration_not_configured", "internal_error", "rate_limited"}
NO_RESULT = ("install_failed", "crashed", "out_of_memory", "timeout")


class BugState(TypedDict, total=False):
    workflow_id: str
    incident: dict[str, Any]
    project: dict[str, Any]
    commit: str
    baseline: dict[str, Any]
    test_attempt: int
    test: dict[str, Any] | None
    reproduction: dict[str, Any]
    tests_tried: Annotated[list[dict[str, Any]], add]
    fix_attempt: int
    fix: dict[str, Any]
    fixes_tried: Annotated[list[dict[str, Any]], add]
    remediation: dict[str, Any]
    approval: str
    delivery: dict[str, Any]
    outcome: BugOutcome
    outcome_detail: str
    result: dict[str, Any]


class SandboxUnusableError(Exception):
    """The project cannot be run. Trying again would not help."""


def _counts(result: SandboxResult, without: str | None = None) -> dict[str, int]:
    """The project's own tests by outcome. `without` is the file with the new test, which is shown on its own."""
    tests = [t for t in result.tests if t.id.split("::")[0] != without]
    return {k: sum(t.outcome == k for t in tests) for k in ("passed", "failed", "skipped")}


def _squash(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().lower()


class BugNodes(WorkflowNodes):
    # -- helpers -----------------------------------------------------------------------------------------------

    async def _save(self, state: BugState, **parts: Any) -> dict[str, Any]:
        """What the page shows. Written after each step, so people can follow along."""
        result = {**state.get("result", {}), **parts}
        async with self._db.session() as s:
            await s.execute(
                update(Workflow)
                .where(Workflow.id == uuid.UUID(state["workflow_id"]))
                .values(bug_result=result)
            )
        return result

    async def _snapshot(self, state: BugState) -> Snapshot:
        async with self._db.session() as s:
            project = await s.get_one(CodeProject, uuid.UUID(state["project"]["id"]))
        try:
            return await self._deps.source.load(project, state["commit"])
        except IntegrationError as exc:
            raise DependencyUnavailableError(exc.message) from exc

    async def _sandbox(self, state: BugState, agent: str, **arguments: Any) -> tuple[SandboxResult, str]:
        result = await self._tool(
            state,  # type: ignore[arg-type]
            "run_tests_in_sandbox",
            {"project_id": state["project"]["id"], "commit": state["commit"], **arguments},
            agent=agent,
        )
        if not result.ok:
            code, message = result.error_code or "", result.error or "The sandbox failed"
            if code in REPAIRABLE or re.fullmatch(r"http_(401|403|429|5\d\d)", code):
                raise DependencyUnavailableError(f"The code could not be run: {message}")
            raise SandboxUnusableError(message)
        return SandboxResult.model_validate(result.output), result.ref

    # -- steps -------------------------------------------------------------------------------------------------

    async def load_code(self, state: BugState) -> BugState:
        async with self._db.session() as s:
            incident = (await s.get_one(Workflow, uuid.UUID(state["workflow_id"]))).incident
            project = incident.project
            assert project is not None
        bug = incident.bug or {}
        update_: BugState = {
            "incident": {
                "id": str(incident.id),
                "number": incident.number,
                "reference": incident.reference,
                "title": incident.title,
                "description": incident.description,
                "steps": bug.get("steps"),
                "expected": bug.get("expected"),
                "actual": bug.get("actual"),
            },
            "project": {
                "id": str(project.id),
                "name": project.name,
                "source": project.source,
                "repository": project.repository,
                "branch": project.branch,
            },
            "test_attempt": 0,
            "fix_attempt": 0,
        }
        merged: Any = {**state, **update_}
        await self._ticket(merged, "change_incident_status", status=IncidentStatus.INVESTIGATING)
        try:
            commit = await self._deps.source.head(project)
            snapshot = await self._deps.source.load(project, commit)
            requirements = snapshot.requirements()
        except IntegrationError as exc:
            if exc.transient or exc.code in ("http_401", "http_403"):
                raise DependencyUnavailableError(exc.message) from exc
            return {**update_, "outcome": "code_not_runnable", "outcome_detail": exc.message}
        except AppError as exc:
            return {**update_, "outcome": "code_not_runnable", "outcome_detail": exc.message}
        update_["commit"] = commit
        update_["result"] = await self._save(
            {**state, **update_},
            project={k: update_["project"][k] for k in ("name", "source", "repository", "branch")},
            commit=commit,
            files=len(snapshot.source_files),
            test_files=len(snapshot.test_files),
            requirements=requirements,
        )
        return update_

    async def existing_tests(self, state: BugState) -> BugState:
        """How the project behaves before anyone touches it. A fix is compared with this."""
        try:
            result, ref = await self._sandbox(state, "workflow")
        except SandboxUnusableError as exc:
            return {"outcome": "code_not_runnable", "outcome_detail": str(exc)}
        shown = await self._save(
            state,
            limits=result.limits,
            baseline={
                "status": result.status,
                **_counts(result),
                "failing": sorted(result.names("failed"))[:20],
                "collection_errors": [e.model_dump() for e in result.collection_errors[:5]],
                "duration_ms": result.duration_ms,
                "ref": ref,
            },
        )
        if result.status in NO_RESULT:
            reason = {
                "install_failed": "The project's dependencies could not be installed",
                "timeout": f"The project's own tests take longer than {result.limits.get('timeout_seconds')} seconds",
                "out_of_memory": "The project's own tests need more memory than the sandbox allows",
                "crashed": "The project's own tests ended the container without a result",
            }[result.status]
            tail = result.output.strip()[-1200:]
            return {
                "result": shown,
                "outcome": "code_not_runnable",
                "outcome_detail": f"{reason}.\n{tail}" if tail else f"{reason}.",
            }
        return {"result": shown, "baseline": result.model_dump(exclude={"output", "lines"})}

    async def write_test(self, state: BugState) -> BugState:
        snapshot = await self._snapshot(state)
        attempt = state["test_attempt"] + 1
        ticket = {k: state["incident"][k] for k in ("title", "description", "steps", "expected", "actual")}
        files, left = relevant_files(snapshot, " ".join(v for v in ticket.values() if v))
        example = next((snapshot.text(p) for p in snapshot.test_files if "conftest" not in p), None)
        brief = {
            "ticket": ticket,
            "files": {k: redact_code(v) for k, v in files.items()},
            "not_shown": left[:200],
            "example_test": redact_code(example)[:5000] if example else None,
            "earlier_tests": state.get("tests_tried", []),
        }
        agent = AGENTS["reproduction_agent"]
        assert isinstance(agent, ReproductionAgent)
        answer, _ = await self._agents.run(
            agent.name,
            uuid.UUID(state["workflow_id"]),
            await self._principal(state),  # type: ignore[arg-type]
            attempt,
            lambda run: agent.write_test(run, brief),
            lambda a: a.understanding,
        )
        if answer.not_enough_information or not answer.test_code:
            detail = answer.not_enough_information or "The agent could not write a test from this ticket."
            if state.get("reproduction", {}).get("passed_attempts"):
                # A test did run and passed. That is a result, whatever the agent says about the ticket afterwards.
                return {"test_attempt": attempt, "outcome": "not_reproduced"}
            return {"test_attempt": attempt, "outcome": "needs_information", "outcome_detail": detail}
        quote = _squash(answer.expected_quote or "")
        said = _squash(" ".join(v for v in ticket.values() if v))
        return {
            "test_attempt": attempt,
            "test": {
                "path": test_location(snapshot, state["incident"]["number"]),
                "content": answer.test_code.replace("\r\n", "\n").rstrip() + "\n",
                "understanding": answer.understanding,
                "expected_quote": answer.expected_quote,
                "quote_found": len(quote) >= 3 and quote in said,
            },
        }

    async def reproduce(self, state: BugState) -> BugState:
        test = state["test"]
        assert test is not None
        file = {k: test[k] for k in ("path", "content")}
        ref: str | None = None
        result = SandboxResult(status="broken")
        try:
            check_test(test["content"])
            result, ref = await self._sandbox(state, "reproduction_agent", test=file, only_new_test=True)
            verdict, detail = judge_reproduction(result)
            if verdict == "reproduced":
                again, _ = await self._sandbox(state, "reproduction_agent", test=file, only_new_test=True)
                if not same_failure(result, again):
                    verdict = "bad_test"
                    detail = "The test does not fail the same way every time, so it proves nothing yet"
        except ChangeError as exc:
            verdict, detail = "bad_test", str(exc)
        except SandboxUnusableError as exc:
            return {"outcome": "code_not_runnable", "outcome_detail": str(exc)}
        row = {"attempt": state["test_attempt"], "verdict": verdict, "detail": detail, "ref": ref}
        previous = state.get("reproduction", {})
        failure = result.failures[0].model_dump() if verdict == "reproduced" else None
        reproduction = {
            "verdict": verdict,
            "detail": detail,
            "failure": failure,
            "lines": result.lines if verdict == "reproduced" else {},
            "passed_attempts": previous.get("passed_attempts", 0) + (verdict == "not_reproduced"),
        }
        shown = await self._save(
            state,
            reproduction={
                **row,
                "test": test,
                "failure": failure,
                "attempts": [*state.get("result", {}).get("reproduction", {}).get("attempts", []), row],
            },
        )
        return {
            "reproduction": reproduction,
            "result": shown,
            "tests_tried": [{"test": test["content"], "verdict": verdict, "what_happened": detail}],
        }

    async def propose_fix(self, state: BugState) -> BugState:
        snapshot = await self._snapshot(state)
        attempt = state["fix_attempt"] + 1
        test, reproduction = state["test"], state["reproduction"]
        assert test is not None
        ticket = {k: state["incident"][k] for k in ("title", "description", "steps", "expected", "actual")}
        lines_run = {p: n for p, n in reproduction["lines"].items() if p in snapshot.source_files}
        files, left = relevant_files(
            snapshot, " ".join(v for v in ticket.values() if v), first=list(lines_run)
        )
        brief = {
            "ticket": ticket,
            "test": {k: test[k] for k in ("path", "content")},
            "failure": reproduction["failure"],
            "lines_run": lines_run,
            "files": {k: redact_code(v) for k, v in files.items()},
            "not_shown": left[:200],
            "earlier_fixes": state.get("fixes_tried", []),
        }
        agent = AGENTS["fix_agent"]
        assert isinstance(agent, FixAgent)
        answer, _ = await self._agents.run(
            agent.name,
            uuid.UUID(state["workflow_id"]),
            await self._principal(state),  # type: ignore[arg-type]
            attempt,
            lambda run: agent.propose(run, brief),
            lambda a: a.cause,
        )
        cause = {
            "cause": answer.cause,
            "explanation": answer.explanation,
            **locate(snapshot, answer.path, answer.faulty_code, lines_run),
        }
        fix = {
            "ok": False,
            "gave_up": not answer.edits,
            "detail": answer.explanation if not answer.edits else "",
            "cause": cause,
            "edits": [e.model_dump() for e in answer.edits],
            "risk": answer.risk,
        }
        return {"fix_attempt": attempt, "fix": fix, "result": await self._save(state, cause=cause)}

    async def check_fix(self, state: BugState) -> BugState:
        fix, test, ref, after = dict(state["fix"]), state["test"], None, None
        assert test is not None
        diff = ""
        if not fix["gave_up"]:
            snapshot = await self._snapshot(state)
            try:
                edits = [Edit.model_validate(e) for e in fix["edits"]]
                changed = apply_edits(snapshot, edits)
                diff = make_diff(snapshot, {**changed, test["path"]: test["content"]})
                file = {k: test[k] for k in ("path", "content")}
                after, ref = await self._sandbox(state, "fix_agent", test=file, edits=fix["edits"])
                before = SandboxResult.model_validate(state["baseline"])
                fix["ok"], fix["detail"] = judge_fix(before, after, test["path"])
            except ChangeError as exc:
                fix["detail"] = f"The change was refused before it ran. {exc}"
            except SandboxUnusableError as exc:
                fix["detail"] = str(exc)
        row = {"attempt": state["fix_attempt"], "ok": fix["ok"], "detail": fix["detail"], "ref": ref}
        shown = await self._save(
            state,
            fix={
                **row,
                "gave_up": fix["gave_up"],
                "risk": fix["risk"],
                "diff": diff,
                "after": {
                    "status": after.status,
                    **_counts(after, without=test["path"]),
                    "duration_ms": after.duration_ms,
                }
                if after
                else None,
                "attempts": [*state.get("result", {}).get("fix", {}).get("attempts", []), row],
            },
        )
        return {
            "fix": fix,
            "result": shown,
            "fixes_tried": [
                {"cause": fix["cause"]["cause"], "edits": fix["edits"], "turned_down": fix["detail"]}
            ],
        }

    async def request_approval(self, state: BugState) -> BugState:
        workflow_id, principal = uuid.UUID(state["workflow_id"]), await self._principal(state)  # type: ignore[arg-type]
        fix, test, incident, shown = state["fix"], state["test"], state["incident"], state["result"]
        assert test is not None
        title, body = build_pull_request(incident, shown)
        before, after = shown["baseline"], shown["fix"]["after"]
        actions = [
            {
                "tool_name": "open_pull_request",
                "arguments": PullRequestInput.model_validate(
                    {
                        "project_id": state["project"]["id"],
                        "project": state["project"]["name"],
                        "commit": state["commit"],
                        "branch": f"opspilot/bug-{incident['number']}-{state['workflow_id'][:8]}",
                        "title": title,
                        "body": body,
                        "edits": fix["edits"],
                        "test": {k: test[k] for k in ("path", "content")},
                    }
                ).model_dump(mode="json"),
                "risk": Risk.SENSITIVE.value,
                "rationale": fix["cause"]["explanation"],
            }
        ]
        checks = [
            f"The new test fails without the fix and passes with it. Of the project's own tests, {before['passed']} "
            f"passed before and {after['passed']} pass with the fix."
        ]
        warnings = []
        if not test["quote_found"]:
            warnings.append(
                "The expected result is the agent's reading. The ticket does not say it in these words"
            )
        if not fix["cause"]["ran"]:
            warnings.append("The agent's explanation points at code that the failing test did not run")
        if before["failed"]:
            warnings.append(
                f"{before['failed']} of the project's own tests already failed before this change"
            )
        if not before["passed"]:
            warnings.append(
                "The project has no passing tests of its own, so nothing else guards against side effects"
            )
        async with self._db.session() as s:
            await s.execute(delete(RemediationPlan).where(RemediationPlan.workflow_id == workflow_id))
            plan = RemediationPlan(
                workflow_id=workflow_id,
                attempt=1,
                summary=fix["cause"]["cause"],
                risk_summary=fix["risk"],
                expected_impact=checks[0],
                prerequisites=warnings,
                manual_steps=[],
            )
            s.add(plan)
            await s.flush()
            await self._request_decisions(s, workflow_id, plan.id, actions, principal)
        await self._events.emit(workflow_id, "plan.proposed", "fix_agent", plan={"summary": plan.summary})
        await self._ticket(state, "change_incident_status", status=IncidentStatus.AWAITING_APPROVAL)  # type: ignore[arg-type]
        return {
            "remediation": {"id": str(plan.id), "actions": actions},
            "result": await self._save(state, warnings=warnings),
        }

    async def deliver(self, state: BugState) -> BugState:
        action = state["remediation"]["actions"][0]
        result = await self._tool(
            state,  # type: ignore[arg-type]
            action["tool_name"],
            action["arguments"],
            approval_id=uuid.UUID(action["approval_id"]),
        )
        async with self._db.session() as s:
            await s.execute(
                update(RemediationPlan)
                .where(RemediationPlan.id == uuid.UUID(state["remediation"]["id"]))
                .values(status=PlanStatus.EXECUTED if result.ok else PlanStatus.FAILED)
            )
        if not result.ok or result.output is None:
            return {"outcome": "execution_failed", "outcome_detail": result.error or "The result is unknown"}
        delivery = result.output
        return {
            "delivery": delivery,
            "outcome": "pull_request_opened" if delivery["kind"] == "pull_request" else "patch_ready",
            "outcome_detail": delivery["detail"],
            "result": await self._save(state, delivery=delivery),
        }

    async def finish(self, state: BugState) -> BugState:
        workflow_id = uuid.UUID(state["workflow_id"])
        outcome: BugOutcome = state.get("outcome") or self._undecided(state)
        detail = state.get("outcome_detail") or (
            state["fix"]["detail"] if outcome == "no_fix" else state["reproduction"]["detail"]
            if outcome in ("not_reproduced", "test_failed") else ""
        )  # fmt: skip
        text = {
            "pull_request_opened": "The bug was reproduced and a tested fix is in a pull request.",
            "patch_ready": "The bug was reproduced and a tested fix is approved.",
            "not_reproduced": "The bug could not be reproduced. The code already does what the test expects.",
            "needs_information": "The ticket does not say enough to write a test.",
            "test_failed": "No working test could be written for this ticket. An engineer needs to look.",
            "no_fix": "The bug was reproduced, but no fix passed the tests. An engineer can start from the failing test.",
            "code_not_runnable": "The project could not be run in the sandbox.",
            "rejected": "The bug was reproduced, but the fix was rejected.",
            "expired": "The bug was reproduced, but nobody decided on the fix in time.",
            "execution_failed": "The fix was approved, but the pull request could not be opened.",
        }[outcome]
        status = {
            "pull_request_opened": IncidentStatus.REMEDIATING,
            "patch_ready": IncidentStatus.REMEDIATING,
            "not_reproduced": IncidentStatus.OPEN,
            "needs_information": IncidentStatus.OPEN,
        }.get(outcome, IncidentStatus.ESCALATED)
        result = await self._save(state, summary=text, detail=detail)
        await self._ticket(state, "add_incident_comment", body=f"{text}\n{detail}".strip()[:4000])  # type: ignore[arg-type]
        await self._ticket(state, "change_incident_status", status=status, resolution=text)  # type: ignore[arg-type]
        async with self._db.session() as s:
            await s.execute(
                update(Workflow)
                .where(Workflow.id == workflow_id)
                .values(outcome=outcome, report_markdown=build_bug_report(state["incident"], result))
            )
        await self._events.emit(workflow_id, "report.ready", outcome=outcome)
        return {"outcome": outcome}

    @staticmethod
    def _undecided(state: BugState) -> BugOutcome:
        if state.get("fix"):
            return "no_fix"
        return "not_reproduced" if state["reproduction"]["passed_attempts"] else "test_failed"
