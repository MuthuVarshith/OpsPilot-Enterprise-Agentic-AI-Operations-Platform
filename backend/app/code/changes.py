"""Checks and applies the edits a model proposes. Plain code, so a model cannot talk its way past it."""

from __future__ import annotations

import ast
import difflib
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from app.code.source import Snapshot, is_test_path

MAX_CHANGED_LINES = 80
MAX_TEST_CHARS = 20_000


class Edit(BaseModel):
    """Replaces one passage of a file with another."""

    model_config = ConfigDict(extra="forbid")
    path: str = Field(max_length=300)
    old: str = Field(min_length=1, max_length=20_000)
    new: str = Field(max_length=20_000)


class NewTest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    path: str = Field(max_length=300, pattern=r"^([\w.-]+/)*test_[\w-]+\.py$")
    content: str = Field(min_length=1, max_length=MAX_TEST_CHARS)


class ChangeError(ValueError):
    """The message is shown to the model, so that it can correct itself."""


def apply_edits(snapshot: Snapshot, edits: list[Edit]) -> dict[str, str]:
    """The new text of every changed file. Refuses anything that is not a small, exact change to the project's code."""
    if not edits:
        raise ChangeError("No edit was given")
    changed: dict[str, str] = {}
    for edit in edits:
        before = snapshot.text(edit.path)
        if before is None:
            raise ChangeError(f"There is no file {edit.path}")
        if is_test_path(edit.path):
            raise ChangeError(f"{edit.path} is a test. A fix must change the code and not the tests")
        if not edit.path.endswith(".py"):
            raise ChangeError(f"{edit.path} is not a Python file")
        text, old, new = changed.get(edit.path, before), edit.old, edit.new
        if "\r\n" in text and "\r\n" not in old:
            old, new = old.replace("\n", "\r\n"), new.replace("\n", "\r\n")
        found = text.count(old)
        if found != 1:
            raise ChangeError(
                f"The passage to replace appears {found} times in {edit.path}. It must be copied exactly and appear once"
            )
        changed[edit.path] = text.replace(old, new)
    lines = 0
    for path, text in changed.items():
        before = snapshot.text(path) or ""
        if text == before:
            raise ChangeError(f"The edit does not change {path}")
        try:
            ast.parse(text)
        except (SyntaxError, ValueError) as exc:
            raise ChangeError(f"{path} would no longer be valid Python: {exc}") from exc
        lines += sum(x[0] in "+-" for x in diff_lines(path, before, text)[2:])
    if lines > MAX_CHANGED_LINES:
        raise ChangeError(f"The change touches {lines} lines. The limit is {MAX_CHANGED_LINES}")
    return changed


def check_test(content: str) -> None:
    if len(content) > MAX_TEST_CHARS:
        raise ChangeError("The test is too long")
    try:
        tree = ast.parse(content)
    except (SyntaxError, ValueError) as exc:
        raise ChangeError(f"The test is not valid Python: {exc}") from exc
    names = [n.name for n in ast.walk(tree) if isinstance(n, ast.FunctionDef | ast.AsyncFunctionDef)]
    if not any(n.startswith("test") for n in names):
        raise ChangeError("The file has no function whose name starts with test_")


def test_location(snapshot: Snapshot, number: int) -> str:
    """Next to the tests the project already has. The path is never chosen by a model."""
    folders = {p.rpartition("/")[0] for p in snapshot.test_files}
    folder = min(folders, key=lambda f: (f != "tests", f.count("/"), f)) if folders else "tests"
    path = f"{folder}/test_bug_{number}.py".lstrip("/")
    while path in snapshot.files:
        path = path.removesuffix(".py") + "_again.py"
    return path


test_location.__test__ = False  # type: ignore[attr-defined]


def diff_lines(path: str, before: str, after: str) -> list[str]:
    return list(
        difflib.unified_diff(
            before.splitlines(),
            after.splitlines(),
            f"a/{path}" if before else "/dev/null",
            f"b/{path}",
            lineterm="",
        )
    )


def make_diff(snapshot: Snapshot, changed: dict[str, str]) -> str:
    files = sorted(changed.items(), key=lambda f: (is_test_path(f[0]), f[0]))  # the code first, then the test
    parts = [diff_lines(path, snapshot.text(path) or "", text) for path, text in files]
    return "\n".join(line for part in parts for line in part) + "\n"


def locate(snapshot: Snapshot, path: str, quote: str, lines_run: dict[str, list[int]]) -> dict[str, Any]:
    """Looks up the code a model blames. It counts as confirmed only if it is there and the failing test ran it."""
    text = (snapshot.text(path) or "").replace("\r\n", "\n")
    quote = quote.replace("\r\n", "\n").strip("\n")
    result: dict[str, Any] = {
        "path": path,
        "quote": quote,
        "found": False,
        "ran": False,
        "start": None,
        "lines": [],
    }
    if not quote.strip() or text.count(quote) != 1:
        stripped = quote.strip()
        if not stripped or text.count(stripped) != 1:
            return result
        quote = stripped
    all_lines = text.splitlines()
    first = text[: text.index(quote)].count("\n") + 1
    last = first + quote.count("\n")
    ran = set(lines_run.get(path, []))
    start, end = max(1, first - 4), min(len(all_lines), last + 4)
    result.update(
        found=True,
        ran=bool(ran & set(range(first, last + 1))),
        start=first,
        lines=[
            {"number": n, "text": all_lines[n - 1], "blamed": first <= n <= last, "ran": n in ran}
            for n in range(start, end + 1)
        ],
    )
    return result
