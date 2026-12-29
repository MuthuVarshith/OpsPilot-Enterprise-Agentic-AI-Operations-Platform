"""Rules that stand in for a model on bug tickets. They know a few common mistakes and not which ticket is being worked on.

A ticket needs a Python example with >>> for the rules to write a test from it. Every fix they suggest is tried in the
sandbox like one from a model, so a wrong guess is turned down there.
"""

from __future__ import annotations

import ast
import re
from typing import Any

PREFIX = "[mock] "
VALUE = re.compile(r"-?\d+(?:\.\d+)?|'[^']*'|\"[^\"]*\"|\b(?:True|False|None)\b")
COMPARISON = re.compile(r"(?<![<>=!-])([<>])(?![<>=])")


def _expected_value(ticket: dict[str, Any]) -> str | None:
    found = VALUE.search(ticket.get("expected") or "")
    return found.group() if found else None


def reproduction(context: dict[str, Any]) -> dict[str, Any]:
    ticket = context["ticket"]
    lines = [x.strip()[4:] for x in (ticket.get("steps") or "").splitlines() if x.strip().startswith(">>> ")]
    value = _expected_value(ticket)
    if not lines or value is None:
        return {
            "understanding": PREFIX + "The ticket has no example that the rules can read.",
            "expected_quote": None,
            "test_code": None,
            "not_enough_information": PREFIX
            + "The rule engine needs a Python example with >>> in the steps and a value in the expected result. "
            "A language model can also work from plain text.",
        }
    *setup, call = lines
    imports = [x for x in setup if x.startswith(("from ", "import "))]
    rest = [x for x in setup if x not in imports]
    body = [*rest, f"assert {call} == {value}"]
    code = "\n".join([*imports, "", "", "def test_reported_behaviour():", *(f"    {x}" for x in body)]) + "\n"
    return {
        "understanding": f"{PREFIX}{call} should give {value}.",
        "expected_quote": (ticket["expected"].splitlines() or [""])[0],
        "test_code": code,
        "not_enough_information": None,
    }


def _nothing(reason: str) -> dict[str, Any]:
    return {
        "cause": PREFIX + "No rule fits this failure.",
        "path": "",
        "faulty_code": "",
        "explanation": PREFIX + reason,
        "edits": [],
        "risk": PREFIX + "None, because nothing is changed.",
    }


def _proposal(cause: str, path: str, line: str, new: str, explanation: str) -> dict[str, Any]:
    return {
        "cause": PREFIX + cause,
        "path": path,
        "faulty_code": line.strip(),
        "explanation": PREFIX + explanation,
        "edits": [{"path": path, "old": line, "new": new}],
        "risk": PREFIX + "Callers that relied on the old behaviour in this case see a different result.",
    }


def fix(context: dict[str, Any]) -> dict[str, Any]:
    files, lines_run = context["files"], context["lines_run"]
    failure = context["failure"]
    tried = {e["new"] for x in context["earlier_fixes"] for e in x["edits"]}
    candidates: list[dict[str, Any]] = []

    def once(path: str, line: str) -> bool:
        return files[path].count(line) == 1

    frames = [f for f in failure.get("frames") or [] if f["path"] in files]
    if frames:
        path, number = frames[-1]["path"], frames[-1]["line"]
        line = files[path].splitlines()[number - 1]
        indent = line[: len(line) - len(line.lstrip())]
        name = re.search(r"/\s*len\((\w+)\)", line)
        if failure["exception"] == "ZeroDivisionError" and name:
            guard = f"{indent}if not {name[1]}:\n{indent}    return 0\n{line}"
            candidates.append(
                _proposal(
                    f"The code divides by the length of {name[1]}, which is 0 when it is empty.",
                    path,
                    line,
                    guard,
                    f"An empty {name[1]} now gives 0.",
                )
            )
        lookup = re.search(r"(\w+)\[(.+)\]", line)
        value = _expected_value(context["ticket"])
        if failure["exception"] == "KeyError" and lookup and value:
            default = _constant_with(files[path], value) or value
            new = line.replace(lookup[0], f"{lookup[1]}.get({lookup[2]}, {default})")
            candidates.append(
                _proposal(
                    f"{lookup[1]} has no entry for this key, and nothing handles that.",
                    path,
                    line,
                    new,
                    f"A key that is missing now gives {default}.",
                )
            )
    elif failure["exception"] == "AssertionError":
        for path, numbers in lines_run.items():
            text = files.get(path, "").splitlines()
            for number in numbers:
                line = text[number - 1] if number <= len(text) else ""
                if line.lstrip().startswith(("if ", "elif ", "while ")) and COMPARISON.search(line):
                    new = COMPARISON.sub(r"\1=", line, count=1)
                    candidates.append(
                        _proposal(
                            "The comparison leaves out the limit itself.",
                            path,
                            line,
                            new,
                            "A value that is exactly at the limit is now included.",
                        )
                    )
    for candidate in candidates:
        edit = candidate["edits"][0]
        if edit["new"] not in tried and once(edit["path"], edit["old"]):
            return candidate
    return _nothing("The rule engine knows only a few common mistakes. Use a language model for this one.")


def _constant_with(text: str, value: str) -> str | None:
    """The name of a module constant with this value, so that the fix does not repeat a number."""
    try:
        tree, wanted = ast.parse(text), ast.literal_eval(value)
    except (SyntaxError, ValueError):
        return None
    for node in tree.body:
        if (
            isinstance(node, ast.Assign)
            and isinstance(node.value, ast.Constant)
            and node.value.value == wanted
        ):
            if isinstance(node.targets[0], ast.Name):
                return node.targets[0].id
    return None
