"""The two agents for bug tickets. They only write text: a test and an edit. Plain code decides what the results mean."""

from __future__ import annotations

from typing import Any

from app.agents.base import Agent, AgentRun, untrusted
from app.agents.contracts import FixProposal, ReproductionTest

CODE_CHARS = 90_000


def _files(files: dict[str, str]) -> str:
    return "\n\n".join(f"=== {path} ===\n{text}" for path, text in files.items())


class ReproductionAgent(Agent):
    name, title = "reproduction_agent", "Bug Reproduction Agent"
    role = """
Turn a tester's ticket into one automated test that shows the bug.
- Write a complete pytest file. The test must fail while the bug exists and pass once the code does what the tester expects.
- Test what the ticket says should happen. Do not test how the code happens to work today, and do not invent requirements.
- Call the project's own code with the inputs from the ticket. Import only the project, pytest and the standard library.
- There is no network, and only the project's own files exist. Do not replace the function that you are testing with a mock.
- Read the code to find the right function, its argument types and its units.
- If the ticket does not say what goes wrong or what should happen, explain in not_enough_information what is missing. Do not guess.
"""

    async def write_test(self, run: AgentRun, brief: dict[str, Any]) -> ReproductionTest:
        prompt = f"""
The ticket:
{untrusted(brief["ticket"])}

The project's source files:
{untrusted(_files(brief["files"]), CODE_CHARS)}

Source files not shown: {", ".join(brief["not_shown"]) or "none"}

One of the project's test files, as an example of its style:
{untrusted(brief["example_test"] or "The project has no tests.")}

Your earlier attempts at this ticket and what happened when they ran:
{untrusted(brief["earlier_tests"] or "None yet.", CODE_CHARS)}

Write the test file now. If an earlier test passed, the code already does what that test expects: look again at what the ticket really describes. Do not change a test only to make it fail.""".strip()
        return await self.decide(run, prompt, ReproductionTest, brief)


class FixAgent(Agent):
    name, title = "fix_agent", "Code Fix Agent"
    role = """
Find why a failing test fails, and propose the smallest change to the code that corrects it.
- Name the faulty lines and copy them exactly. They must be lines that the failing test ran.
- Correct the general cause. Never special-case the values from the test.
- Change only what is needed. Do not reformat, rename or tidy up anything else, and do not touch tests.
- Follow the behaviour that the ticket, the names and the docstrings describe.
- Each edit replaces one passage. Copy `old` character for character from the file, with enough lines to appear only once.
- If you cannot find a correct fix, return no edits and say why in the explanation.
"""

    async def propose(self, run: AgentRun, brief: dict[str, Any]) -> FixProposal:
        prompt = f"""
The ticket:
{untrusted(brief["ticket"])}

The test that reproduces it, {brief["test"]["path"]}:
{untrusted(brief["test"]["content"], CODE_CHARS)}

How it fails:
{untrusted(brief["failure"])}

Line numbers that the failing test ran, by file:
{untrusted(brief["lines_run"])}

The project's source files, the ones the test ran through first:
{untrusted(_files(brief["files"]), CODE_CHARS)}

Source files not shown: {", ".join(brief["not_shown"]) or "none"}

Fixes you already tried and why each was turned down:
{untrusted(brief["earlier_fixes"] or "None yet.", CODE_CHARS)}

Explain the cause and give the edits.""".strip()
        return await self.decide(run, prompt, FixProposal, brief)
