from __future__ import annotations

import json
import re
from typing import Any

from pydantic import BaseModel, ValidationError

from app.llm.interfaces.types import InvalidOutputError

_THINK = re.compile(r"<think>.*?</think>", re.S)


def extract_json(text: str) -> Any:
    """Find the JSON value in a reply that may be wrapped in reasoning, prose or a code fence."""
    text = _THINK.sub("", text).strip()
    decoder = json.JSONDecoder()
    for start in (m.start() for m in re.finditer(r"[{\[]", text)):
        try:
            return decoder.raw_decode(text[start:])[0]
        except json.JSONDecodeError:
            continue
    raise InvalidOutputError("The reply contains no valid JSON")


def parse_model[T: BaseModel](text: str, schema: type[T]) -> T:
    try:
        return schema.model_validate(extract_json(text))
    except ValidationError as exc:
        problems = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors()[:6])
        raise InvalidOutputError(f"The reply does not match {schema.__name__}: {problems}") from exc


def inline_refs(schema: dict[str, Any]) -> dict[str, Any]:
    """Expand $ref, because hosted endpoints differ in how well they support it."""
    defs = schema.get("$defs", {})

    def walk(node: Any) -> Any:
        if isinstance(node, dict):
            if "$ref" in node:
                return walk(defs[node["$ref"].split("/")[-1]])
            return {
                k: walk(v)
                for k, v in node.items()
                if k not in ("$defs", "title", "default") or (isinstance(v, dict) and k == "title")
            }
        if isinstance(node, list):
            return [walk(v) for v in node]
        return node

    return walk(schema)
