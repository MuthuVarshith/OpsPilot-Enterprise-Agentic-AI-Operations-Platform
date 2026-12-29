"""Removes credentials from anything that is logged, stored as an event, or sent to a model."""

from __future__ import annotations

import re
from typing import Any

MASK = "[redacted]"
_SENSITIVE_KEY = re.compile(
    r"(pass(word|wd)|secret|api[_-]?key|authorization|cookie|private[_-]?key|(access|refresh|api|auth|bearer)_?token$|^token$)",
    re.I,
)
_PATTERNS = [
    re.compile(r"\beyJ[\w-]{8,}\.[\w-]{8,}\.[\w-]*"),
    re.compile(r"(?i)\b(bearer|basic)\s+[a-z0-9._~+/=-]{12,}"),
    re.compile(r"\b(AIza[\w-]{30,}|nvapi-[\w-]{20,}|gh[pousr]_\w{30,}|AKIA[0-9A-Z]{16}|sk-[\w-]{20,})"),
    re.compile(r"(?i)\b(password|passwd|pwd|secret|api[_-]?key|token)\s*[=:]\s*[^\s,;&\"']+"),
    re.compile(r"(?<=://)[^/\s:@]+:[^/\s@]+(?=@)"),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z ]*PRIVATE KEY-----"),
]


# Real credentials only. The wider patterns above would also hit harmless code such as `token = read_token()`.
_IN_CODE = [_PATTERNS[0], _PATTERNS[2], _PATTERNS[4], _PATTERNS[5]]


def redact_code(text: str) -> str:
    for pattern in _IN_CODE:
        text = pattern.sub(MASK, text)
    return text


def redact_text(text: str) -> str:
    for pattern in _PATTERNS:
        text = pattern.sub(MASK, text)
    return text


def redact(value: Any) -> Any:
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, dict):
        return {
            k: MASK if isinstance(k, str) and _SENSITIVE_KEY.search(k) else redact(v)
            for k, v in value.items()
        }
    if isinstance(value, list | tuple):
        return [redact(v) for v in value]
    return value
