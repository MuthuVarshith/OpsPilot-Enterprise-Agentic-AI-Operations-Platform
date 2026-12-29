"""The text of the pull request and of the report. Both only repeat what is saved, so neither can claim more."""

from __future__ import annotations

import re
from typing import Any


def _quiet(text: str | None) -> str:
    """Ticket text goes into GitHub, where a bare @name would notify a stranger and #12 would link to something else."""
    return re.sub(r"([@#])(?=\w)", "\\1\u200b", text or "")


def _fence(text: str, language: str = "") -> str:
    longest = max((len(m) for m in re.findall(r"`+", text)), default=0)
    ticks = "`" * max(3, longest + 1)
    return f"{ticks}{language}\n{text.rstrip()}\n{ticks}"


def _sections(incident: dict[str, Any], r: dict[str, Any]) -> list[str]:
    parts: list[str] = []
    reproduction, cause, fix = r.get("reproduction"), r.get("cause"), r.get("fix")
    if reproduction:
        test = reproduction["test"]
        parts += ["## Reproduced" if reproduction["verdict"] == "reproduced" else "## Not reproduced"]
        parts += [_quiet(reproduction["detail"])[:1500]]
        if test["quote_found"]:
            parts += [f"Expected, in the ticket's words: “{_quiet(test['expected_quote'])}”"]
        else:
            parts += [
                "The expected result is the agent's reading. The ticket does not say it in these words."
            ]
        parts += [f"The test, `{test['path']}`:", _fence(test["content"], "python")]
    if cause and cause["found"]:
        ran = (
            "The failing test ran these lines."
            if cause["ran"]
            else "The failing test did not run these lines."
        )
        parts += [
            "## Cause",
            _quiet(cause["cause"]),
            f"`{cause['path']}`, line {cause['start']}. {ran}",
            _fence(cause["quote"], "python"),
            _quiet(cause["explanation"]),
        ]
    elif cause:
        parts += [
            "## Cause",
            _quiet(cause["cause"]),
            "The code the agent quoted was not found in the project."
            if cause["quote"]
            else "The agent did not point at any code.",
        ]
    if fix and fix.get("after"):
        before, after = r["baseline"], fix["after"]
        parts += [
            "## Tests before and after",
            "| | Without the fix | With the fix |\n|---|---|---|\n"
            f"| The new test | Fails | {'Passes' if fix['ok'] else 'See below'} |\n"
            f"| The project's own tests that pass | {before['passed']} | {after['passed']} |\n"
            f"| The project's own tests that fail | {before['failed']} | {after['failed']} |",
        ]
        if not fix["ok"]:
            parts += [_quiet(fix["detail"])[:1500]]
        parts += ["Risk: " + _quiet(fix["risk"])]
    return parts


def build_pull_request(incident: dict[str, Any], r: dict[str, Any]) -> tuple[str, str]:
    title = f"Fix {incident['reference']}: {_quiet(incident['title'])}"[:240]
    limits = r["limits"]
    lines = [
        f"OpsPilot reproduced {incident['reference']} and wrote this fix. A person approved opening the pull request. "
        "Please review it like any other change.",
        *_sections(incident, r),
        f"Tested at commit `{r['commit'][:12]}` in a container without network access "
        f"({limits.get('image')}, {limits.get('memory_mb')} MB).",
    ]
    return title, "\n\n".join(lines)[:39_000]


def build_bug_report(incident: dict[str, Any], r: dict[str, Any]) -> str:
    lines = [f"# {incident['reference']} {incident['title']}", r["summary"], r.get("detail") or ""]
    if "commit" in r:
        lines += [f"Project {r['project']['name']} at commit `{r['commit'][:12]}`."]
    lines += _sections(incident, r)
    if r.get("fix", {}).get("diff"):
        lines += ["## Change", _fence(r["fix"]["diff"], "diff")]
    return "\n\n".join(x for x in lines if x) + "\n"
