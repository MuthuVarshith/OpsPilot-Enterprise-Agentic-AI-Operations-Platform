"""Optional: send the lab's log lines to a Loki server, so the live Loki adapter can be tried against the lab."""

from __future__ import annotations

import asyncio
import json
import logging
import urllib.request
from collections import defaultdict
from datetime import UTC, datetime, timedelta
from typing import Any

from demolab.engine import Lab

log = logging.getLogger("demolab.loki")
RECENT = timedelta(minutes=30)  # Loki refuses lines that are much older than the newest one in a stream.


def payload(entries: list[dict[str, Any]]) -> dict[str, Any]:
    streams: dict[tuple[str, str], list[list[str]]] = defaultdict(list)
    for e in sorted(entries, key=lambda e: e["timestamp"]):
        line = {k: v for k, v in e.items() if k not in ("timestamp", "service", "level", "id")}
        streams[e["service"], e["level"]].append(
            [str(int(e["timestamp"].timestamp() * 1e9)), json.dumps(line)]
        )
    return {
        "streams": [{"stream": {"service": s, "level": lv}, "values": v} for (s, lv), v in streams.items()]
    }


def push(url: str, entries: list[dict[str, Any]]) -> None:
    request = urllib.request.Request(  # noqa: S310 - the address comes from the operator's environment
        f"{url.rstrip('/')}/loki/api/v1/push",
        data=json.dumps(payload(entries)).encode(),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=10):  # noqa: S310
        pass


async def forward(lab: Lab, url: str, interval: float = 2) -> None:
    marker: str | None = None
    while True:
        entries, following = lab.new_logs(marker)
        entries = [e for e in entries if e["timestamp"] > datetime.now(UTC) - RECENT]
        try:
            if entries:
                await asyncio.to_thread(push, url, entries)
            marker = following
        except OSError as exc:
            log.warning("Loki did not take the logs: %s", exc)
        await asyncio.sleep(interval)
