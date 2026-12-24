"""Checks what agents claim against what the tools returned. Plain code, no model involved."""

from __future__ import annotations

import json
import re
from typing import Any

from app.agents.contracts import Findings, Hypothesis
from app.models.enums import EvidenceKind
from app.tools.base import ToolResult

SOURCE_TYPES = {
    "search_logs": "logs",
    "get_error_groups": "logs",
    "query_metrics": "metrics",
    "check_api_health": "health",
    "get_service_status": "infrastructure",
    "get_container_health": "infrastructure",
    "get_service_dependencies": "dependencies",
    "get_deployments": "changes",
    "get_service_config": "changes",
    "search_documentation": "documentation",
    "get_document_chunk": "documentation",
    "find_similar_incidents": "past_incidents",
}
# Documents say what can happen. Only these say what did happen.
MEASURED = {"logs", "metrics", "health", "infrastructure", "dependencies", "changes"}
CAPS = {0: 0.2, 1: 0.5, 2: 0.75, 3: 0.9}


def _flat(text: str) -> str:
    return re.sub(r"[\s\"'\\]+", "", text).lower()


def quoted_in(excerpt: str, output: dict[str, Any]) -> bool:
    needle = _flat(excerpt)
    return len(needle) >= 6 and needle in _flat(json.dumps(output, default=str, ensure_ascii=False))


def ground(
    agent: str, findings: Findings, results: dict[str, ToolResult]
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """Split findings into accepted evidence and rejected items.

    A quote that is really in the cited result makes a fact. No quote, or one that is not there, makes an observation.
    A reference to a result that does not exist, or to a call that failed, is dropped.
    """
    accepted: list[dict[str, Any]] = []
    rejected: list[dict[str, str]] = []
    for item in findings.findings:
        result = results.get(item.tool_ref.strip().upper())
        if result is None or not result.ok or result.output is None:
            rejected.append(
                {
                    "statement": item.statement,
                    "tool_ref": item.tool_ref,
                    "reason": "It cites a result that does not exist",
                }
            )
            continue
        exact = bool(item.excerpt) and quoted_in(item.excerpt or "", result.output)
        if item.excerpt and not exact:
            rejected.append(
                {
                    "statement": item.statement,
                    "tool_ref": item.tool_ref,
                    "reason": "The quote is not in the cited result, so it was kept only as an observation",
                }
            )
        chunk_id = None
        if exact:
            for passage in result.output.get("results", []):
                if isinstance(passage, dict) and quoted_in(item.excerpt or "", passage):
                    chunk_id = str(passage.get("chunk_id"))
                    break
        accepted.append(
            {
                "agent": agent,
                "statement": item.statement,
                "tool_ref": result.ref,
                "tool": result.tool,
                "tool_execution_id": str(result.execution_id),
                "chunk_id": chunk_id,
                "mode": str(result.mode),
                "excerpt": item.excerpt if exact else None,
                "source_type": SOURCE_TYPES.get(result.tool, "other"),
                "kind": (EvidenceKind.FACT if exact else EvidenceKind.OBSERVATION).value,
            }
        )
    return accepted, rejected


def calibrate(
    hypothesis: Hypothesis, evidence: dict[str, dict[str, Any]]
) -> tuple[float, str, list[str], list[str]]:
    """Limit the model's confidence by how many independent kinds of measurement support the cause."""
    supporting = [r for r in dict.fromkeys(hypothesis.supporting) if r in evidence]
    contradicting = [
        r for r in dict.fromkeys(hypothesis.contradicting) if r in evidence and r not in supporting
    ]
    kinds = sorted({evidence[r]["source_type"] for r in supporting} & MEASURED)
    against = {evidence[r]["source_type"] for r in contradicting} & MEASURED
    cap = CAPS[min(len(kinds), 3)]
    value = max(0.05, min(hypothesis.confidence, cap) - 0.1 * len(against))
    reason = f"Supported by {len(kinds)} independent kind{'' if len(kinds) == 1 else 's'} of measurement"
    reason += f" ({', '.join(kinds)})" if kinds else ""
    reason += f", which limits confidence to {cap:.0%}" if hypothesis.confidence > cap else ""
    reason += f". Lowered for contradicting evidence from {', '.join(sorted(against))}" if against else ""
    return round(value, 2), reason + ".", supporting, contradicting
