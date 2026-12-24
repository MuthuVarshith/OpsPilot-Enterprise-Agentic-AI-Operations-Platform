"""Runs the three demo scenarios against a running OpsPilot through its public API, and prints what happened.

    python scripts/demo.py [--url http://localhost:8000] [--scenario http-500] [--report]

Uses only the standard library. Exits with 1 if a scenario does not end as resolved.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.request
from typing import Any

SCENARIOS = ["http-500", "auth-failure", "high-cpu"]


class Client:
    def __init__(self, base: str, email: str, password: str) -> None:
        self.base, self.token = base.rstrip("/") + "/api/v1", ""
        self.token = self.call("POST", "/auth/login", {"email": email, "password": password})["access_token"]

    def call(self, method: str, path: str, body: Any = None) -> Any:
        request = urllib.request.Request(  # noqa: S310
            self.base + path,
            method=method,
            data=None if body is None else json.dumps(body).encode(),
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {self.token}"},
        )
        with urllib.request.urlopen(request, timeout=60) as reply:  # noqa: S310
            raw = reply.read()
            return json.loads(raw) if "json" in reply.headers.get("content-type", "") else raw.decode()


def run(operator: Client, approver: Client, scenario: str, show_report: bool) -> bool:
    print(f"\n=== {scenario} ===")
    workflow_id = operator.call("POST", f"/demo/scenarios/{scenario}/start")["workflow_id"]
    seen = 0
    for _ in range(1200):
        w = operator.call("GET", f"/workflows/{workflow_id}")
        for agent in w["agents"][seen:]:
            if agent["status"] == "running":
                break
            print(f"  {agent['title']:32} {agent['status']:10} {agent['summary']}")
            seen += 1
        if w["status"] == "waiting_approval":
            for request in (a for a in w["approvals"] if a["status"] == "pending"):
                top = w["hypotheses"][0]
                print(f"  Likely cause ({top['confidence']:.0%}): {top['title']}")
                print(f"  Approval needed: {request['tool_name']} {request['arguments']}")
                approver.call(
                    "POST", f"/approvals/{request['id']}/approve", {"comment": "Approved by the demo script"}
                )
                print("  Approved by a second operator")
        elif w["status"] in ("completed", "failed", "cancelled", "paused"):
            print(f"  Finished: {w['status']}, outcome {w['outcome']} {w['status_reason'] or ''}")
            if show_report and w["has_report"]:
                print(operator.call("GET", f"/workflows/{workflow_id}/report"))
            return w["outcome"] == "resolved"
        time.sleep(0.5)
    return False


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--url", default="http://localhost:8000")
    parser.add_argument("--password", default="opspilot-demo")
    parser.add_argument("--scenario", choices=SCENARIOS)
    parser.add_argument("--report", action="store_true")
    args = parser.parse_args()
    operator = Client(args.url, "operator@opspilot.example", args.password)
    approver = Client(args.url, "approver@opspilot.example", args.password)
    results = [
        run(operator, approver, s, args.report) for s in ([args.scenario] if args.scenario else SCENARIOS)
    ]
    print(f"\n{sum(results)} of {len(results)} scenarios resolved")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
