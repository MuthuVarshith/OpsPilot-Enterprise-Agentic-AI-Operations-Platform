"""A small, stateful simulation of a service estate.

Nothing here is a canned answer. Each tick computes traffic, latency, errors, logs and metrics from the current
state of every service. Faults change that state, and so do operational actions, so an action that does not address
the cause leaves the symptoms in place.
"""

from __future__ import annotations

import random
import threading
import uuid
from collections import deque
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

TICK_SECONDS = 5
HISTORY_MINUTES = 45
MAX_LOGS = 20_000
MAX_POINTS = 2_000


class LabError(Exception):
    def __init__(self, code: str, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.code, self.message, self.status = code, message, status


@dataclass
class Deployment:
    version: str
    deployed_at: datetime
    author: str
    summary: str


@dataclass
class Service:
    name: str
    kind: str
    description: str
    base_rps: float
    base_latency_ms: float
    cpu_per_rps: float
    replicas: int
    max_replicas: int
    dependencies: list[str]
    config: dict[str, Any]
    deployments: list[Deployment]
    # runtime state
    started_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    restarts: int = 0
    pool_in_use: float = 0.0
    jwks_cached_kid: str | None = None
    jwks_fetched_at: datetime | None = None
    config_changes: list[dict[str, Any]] = field(default_factory=list)
    metrics: deque[dict[str, Any]] = field(default_factory=lambda: deque(maxlen=MAX_POINTS))

    @property
    def version(self) -> str:
        return self.deployments[-1].version


def _estate(start: datetime) -> dict[str, Service]:
    def dep(version: str, days: float, author: str, summary: str) -> Deployment:
        return Deployment(version, start - timedelta(days=days), author, summary)

    services = [
        Service(
            "orders-api",
            "api",
            "Order creation and lookup API",
            60,
            85,
            0.45,
            3,
            10,
            ["orders-db", "auth-service"],
            {"DB_POOL_SIZE": 30, "DB_POOL_TIMEOUT_SECONDS": 5, "LOG_LEVEL": "INFO"},
            [
                dep("2.12.4", 31, "priya.n", "Add idempotency keys to order creation"),
                dep("2.13.1", 9, "tomasz.w", "Upgrade HTTP client"),
            ],
        ),
        Service(
            "orders-db",
            "database",
            "PostgreSQL primary for orders",
            180,
            4,
            0.12,
            1,
            1,
            [],
            {"MAX_CONNECTIONS": 200},
            [dep("16.4", 120, "dba-team", "Minor version upgrade")],
        ),
        Service(
            "auth-service",
            "api",
            "Validates access tokens issued by the identity provider",
            140,
            22,
            0.16,
            3,
            8,
            ["identity-provider"],
            {"JWKS_CACHE_TTL_SECONDS": 300, "TOKEN_LEEWAY_SECONDS": 30, "LOG_LEVEL": "INFO"},
            [
                dep("4.6.0", 40, "lena.k", "Support ES256 tokens"),
                dep("4.7.2", 18, "lena.k", "Reduce token validation allocations"),
            ],
        ),
        Service(
            "identity-provider",
            "external",
            "Third-party OpenID Connect provider",
            20,
            60,
            0.2,
            2,
            2,
            [],
            {},
            [dep("vendor", 200, "vendor", "Managed by vendor")],
        ),
        Service(
            "catalog-api",
            "api",
            "Product search and catalogue pages",
            90,
            110,
            0.62,
            3,
            12,
            ["search-index"],
            {
                "WORKER_CONCURRENCY": 16,
                "REQUEST_TIMEOUT_MS": 5000,
                "AUTOSCALING_ENABLED": True,
                "LOG_LEVEL": "INFO",
            },
            [dep("7.1.0", 22, "arjun.s", "Facet filters"), dep("7.1.3", 12, "arjun.s", "Fix facet ordering")],
        ),
        Service(
            "search-index",
            "datastore",
            "Search index used by the catalogue",
            90,
            14,
            0.2,
            2,
            4,
            [],
            {},
            [dep("8.15.0", 65, "platform", "Version upgrade")],
        ),
    ]
    for s in services:
        s.started_at = s.deployments[-1].deployed_at
    return {s.name: s for s in services}


SCENARIOS = {
    "http-500": {
        "title": "Orders API returning HTTP 500 errors",
        "description": (
            "Customers cannot place orders. The orders-api in production has been returning HTTP 500 on a large share "
            "of requests for about ten minutes. Support has 40 tickets already."
        ),
        "service": "orders-api",
        "summary": "A release leaks database connections until the pool is exhausted.",
    },
    "auth-failure": {
        "title": "Users are being logged out and cannot sign back in",
        "description": (
            "Since about ten minutes ago users in production get 401 Unauthorized on every page right after signing in. "
            "Refreshing does not help. The auth-service looks involved."
        ),
        "service": "auth-service",
        "summary": "The identity provider rotated its signing key while the key cache lifetime was set far too long.",
    },
    "high-cpu": {
        "title": "Catalogue pages are very slow",
        "description": (
            "Product search and catalogue pages in production are taking several seconds to load and sometimes time out. "
            "The catalog-api dashboards look red."
        ),
        "service": "catalog-api",
        "summary": "Traffic has tripled while autoscaling is off, so the replicas are saturated.",
    },
}


class Lab:
    def __init__(self, seed: int = 7) -> None:
        self._lock = threading.RLock()
        self._seed = seed
        self.reset()

    # -- lifecycle ---------------------------------------------------------------------------------------------

    def reset(self) -> None:
        with self._lock:
            self.rng = random.Random(self._seed)
            self.now = datetime.now(UTC) - timedelta(minutes=HISTORY_MINUTES)
            self.services = _estate(self.now)
            self.logs: deque[dict[str, Any]] = deque(maxlen=MAX_LOGS)
            self.actions: list[dict[str, Any]] = []
            self.traffic: dict[str, float] = {}
            self.active_scenarios: dict[str, datetime] = {}
            self.idp_kid = "idp-2026-06"
            auth = self.services["auth-service"]
            auth.jwks_cached_kid, auth.jwks_fetched_at = self.idp_kid, self.now
            self._log_seq = 0
            self._history = uuid.uuid4().hex
            self.advance(datetime.now(UTC))

    def advance(self, until: datetime) -> None:
        with self._lock:
            while self.now + timedelta(seconds=TICK_SECONDS) <= until:
                self.now += timedelta(seconds=TICK_SECONDS)
                self._tick()

    def start_scenario(self, scenario: str, minutes_ago: float = 10) -> dict[str, Any]:
        """Replay the last few minutes with the fault in place, so its history is computed rather than written by hand."""
        if scenario not in SCENARIOS:
            raise LabError("unknown_scenario", f"No scenario named {scenario}", 404)
        with self._lock:
            self.reset()
            self.now = datetime.now(UTC) - timedelta(minutes=HISTORY_MINUTES)
            self.services = _estate(self.now)
            self.logs.clear()
            auth = self.services["auth-service"]
            auth.jwks_cached_kid, auth.jwks_fetched_at = self.idp_kid, self.now
            fault_at = datetime.now(UTC) - timedelta(minutes=minutes_ago)
            self.advance(fault_at - timedelta(minutes=4))
            self._prepare_fault(scenario)
            self.advance(fault_at)
            self._trigger_fault(scenario)
            self.active_scenarios[scenario] = fault_at
            self.advance(datetime.now(UTC))
            return {"scenario": scenario, "fault_started_at": fault_at.isoformat(), **SCENARIOS[scenario]}

    def _prepare_fault(self, scenario: str) -> None:
        if scenario == "http-500":
            s = self.services["orders-api"]
            s.deployments.append(
                Deployment("2.14.0", self.now, "tomasz.w", "Move order lookup to a manual session scope")
            )
            s.started_at, s.pool_in_use = self.now, 0
            self._log(s, "INFO", "Deployment 2.14.0 rolled out to 3 replicas", event="deployment")
        elif scenario == "auth-failure":
            self._set_config(
                "auth-service",
                "JWKS_CACHE_TTL_SECONDS",
                604800,
                "lena.k",
                "Reduce calls to identity provider",
            )
        elif scenario == "high-cpu":
            self._set_config(
                "catalog-api", "AUTOSCALING_ENABLED", False, "arjun.s", "Pause autoscaling during cost review"
            )

    def _trigger_fault(self, scenario: str) -> None:
        if scenario == "auth-failure":
            self.idp_kid = "idp-2026-12"
            self._log(
                self.services["identity-provider"],
                "INFO",
                "Signing key rotated, new key id idp-2026-12",
                event="key_rotation",
            )
        elif scenario == "high-cpu":
            self.traffic["catalog-api"] = 3.1

    # -- simulation --------------------------------------------------------------------------------------------

    def _tick(self) -> None:
        failures: dict[str, float] = {}
        for name in [
            "orders-db",
            "search-index",
            "identity-provider",
            "auth-service",
            "catalog-api",
            "orders-api",
        ]:
            failures[name] = self._simulate(self.services[name])

    def _simulate(self, s: Service) -> float:
        rng = self.rng
        rps = s.base_rps * self.traffic.get(s.name, 1.0) * rng.uniform(0.94, 1.06)
        if s.name == "catalog-api" and s.config.get("AUTOSCALING_ENABLED"):
            wanted = max(3, min(s.max_replicas, round(rps * s.cpu_per_rps / 40 + 0.5)))
            if wanted > s.replicas:
                s.replicas += 1
                self._log(s, "INFO", f"Autoscaler increased replicas to {s.replicas}", event="autoscale")
        cpu_raw = 6 + rps * s.cpu_per_rps * 2 / s.replicas * rng.uniform(0.95, 1.05)
        cpu = min(cpu_raw, 99.0)
        latency = s.base_latency_ms * rng.uniform(0.9, 1.1)
        error_rate = 0.001 * rng.random()
        auth_rejects = 0.0
        extra: dict[str, float] = {}

        if s.name == "orders-api":
            pool = float(s.config["DB_POOL_SIZE"])
            if s.version == "2.14.0":  # each lookup that raises leaves its connection checked out
                s.pool_in_use = min(pool, s.pool_in_use + 0.55)
            busy = min(pool, s.pool_in_use + rps * 0.09)
            extra = {"db_pool_in_use": round(busy, 1), "db_pool_size": pool}
            if busy >= pool:
                error_rate = rng.uniform(0.55, 0.72)
                latency = s.config["DB_POOL_TIMEOUT_SECONDS"] * 1000 * rng.uniform(0.96, 1.03)
                for _ in range(3):
                    self._log(
                        s,
                        "ERROR",
                        f"sqlalchemy.exc.TimeoutError: QueuePool limit of size {int(pool)} overflow 0 reached, "
                        f"connection timed out, timeout {s.config['DB_POOL_TIMEOUT_SECONDS']:.2f}",
                        exception="sqlalchemy.exc.TimeoutError",
                        path="POST /v1/orders",
                        status=500,
                    )
                self._log(
                    s,
                    "ERROR",
                    "Unhandled exception while creating order, returning HTTP 500",
                    exception="OrderCreationError",
                    path="POST /v1/orders",
                    status=500,
                )
            elif busy > pool * 0.75 and rng.random() < 0.4:
                self._log(
                    s,
                    "WARNING",
                    f"Database pool usage high: {busy:.0f} of {pool:.0f} connections checked out",
                )

        if s.name == "auth-service":
            age = (self.now - (s.jwks_fetched_at or self.now)).total_seconds()
            if age >= float(s.config["JWKS_CACHE_TTL_SECONDS"]):
                self._fetch_jwks(s)
                age = 0
            extra = {"jwks_cache_age_seconds": round(age)}
            if s.jwks_cached_kid != self.idp_kid:
                auth_rejects = rng.uniform(0.82, 0.93)
                for _ in range(3):
                    self._log(
                        s,
                        "ERROR",
                        f"TokenValidationError: signing key '{self.idp_kid}' not found in cached JWKS "
                        f"(cached key '{s.jwks_cached_kid}', cache age {int(age)}s, ttl {s.config['JWKS_CACHE_TTL_SECONDS']}s)",
                        exception="TokenValidationError",
                        path="POST /v1/token/validate",
                        status=401,
                    )

        if cpu_raw > 85:
            overload = min((cpu_raw - 85) / 60, 1.0)
            latency *= 1 + overload * 38
            error_rate = max(error_rate, 0.04 + overload * 0.16)
            self._log(
                s,
                "WARNING",
                f"Worker queue saturated: {int(40 + overload * 260)} requests waiting, all workers busy",
            )
            for _ in range(2):
                self._log(
                    s,
                    "ERROR",
                    f"RequestTimeout: GET /v1/products/search exceeded {s.config.get('REQUEST_TIMEOUT_MS', 5000)} ms",
                    exception="RequestTimeout",
                    path="GET /v1/products/search",
                    status=504,
                )

        if rng.random() < 0.25:
            self._log(s, "INFO", f"Handled {int(rps * TICK_SECONDS)} requests in the last {TICK_SECONDS}s")
        if rng.random() < 0.01:
            self._log(s, "WARNING", "Slow client closed connection before response was sent")

        memory = 42 + (s.pool_in_use * 0.4) + min(cpu, 99) * 0.12 + rng.uniform(-1, 1)
        s.metrics.append(
            {
                "timestamp": self.now,
                "cpu_percent": round(cpu, 1),
                "memory_percent": round(memory, 1),
                "requests_per_second": round(rps, 1),
                "latency_p95_ms": round(latency, 1),
                "error_rate_percent": round(error_rate * 100, 2),
                "unauthorized_rate_percent": round(auth_rejects * 100, 2),
                "replicas": s.replicas,
                **extra,
            }
        )
        return error_rate

    def _fetch_jwks(self, s: Service) -> None:
        s.jwks_cached_kid, s.jwks_fetched_at = self.idp_kid, self.now

    def _log(self, s: Service, level: str, message: str, **fields: Any) -> None:
        self._log_seq += 1
        jitter = timedelta(milliseconds=self.rng.randint(0, TICK_SECONDS * 1000 - 1))
        self.logs.append(
            {
                "id": f"log-{self._log_seq}",
                "timestamp": self.now - jitter,
                "service": s.name,
                "level": level,
                "message": message,
                "instance": f"{s.name}-{self.rng.randint(1, max(1, s.replicas))}",
                "version": s.version,
                **fields,
            }
        )

    # -- reads -------------------------------------------------------------------------------------------------

    def service(self, name: str) -> Service:
        self.advance(datetime.now(UTC))
        if name not in self.services:
            raise LabError("unknown_service", f"No service named {name}", 404)
        return self.services[name]

    def status(self, name: str) -> dict[str, Any]:
        with self._lock:
            s = self.service(name)
            m = s.metrics[-1]
            return {
                "service": s.name,
                "kind": s.kind,
                "description": s.description,
                "state": self._state(m),
                "version": s.version,
                "replicas_ready": s.replicas,
                "replicas_desired": s.replicas,
                "max_replicas": s.max_replicas,
                "restarts": s.restarts,
                "started_at": s.started_at.isoformat(),
                "dependencies": s.dependencies,
                "observed_at": m["timestamp"].isoformat(),
            }

    @staticmethod
    def _state(m: dict[str, Any]) -> str:
        if m["error_rate_percent"] > 25 or m["unauthorized_rate_percent"] > 50:
            return "critical"
        if m["error_rate_percent"] > 2 or m["cpu_percent"] > 85 or m["unauthorized_rate_percent"] > 5:
            return "degraded"
        return "healthy"

    def health(self, name: str) -> dict[str, Any]:
        with self._lock:
            s = self.service(name)
            m = s.metrics[-1]
            checks = {d: self._state(self.services[d].metrics[-1]) for d in s.dependencies}
            state = self._state(m)
            detail = "All checks passing"
            if m.get("db_pool_size") and m["db_pool_in_use"] >= m["db_pool_size"]:
                detail = f"Database connection pool exhausted ({m['db_pool_in_use']:.0f} of {m['db_pool_size']:.0f} in use)"
            elif m["unauthorized_rate_percent"] > 5:
                detail = f"Token validation failing for {m['unauthorized_rate_percent']}% of requests"
            elif m["cpu_percent"] > 85:
                detail = f"CPU at {m['cpu_percent']}%, requests are queueing"
            return {
                "service": name,
                "status": state,
                "http_status": 503 if state == "critical" else 200,
                "latency_ms": m["latency_p95_ms"],
                "detail": detail,
                "dependencies": checks,
                "checked_at": m["timestamp"].isoformat(),
            }

    def query_metrics(self, name: str, minutes: int) -> dict[str, Any]:
        with self._lock:
            s = self.service(name)
            since = self.now - timedelta(minutes=minutes)
            points = [p for p in s.metrics if p["timestamp"] >= since]
            keys = [k for k in points[-1] if k != "timestamp"] if points else []
            step = max(1, len(points) // 60)
            return {
                "service": name,
                "from": since.isoformat(),
                "to": self.now.isoformat(),
                "summary": {
                    k: {
                        "first": points[0].get(k),
                        "last": points[-1][k],
                        "min": min(p.get(k, 0) for p in points),
                        "max": max(p.get(k, 0) for p in points),
                        "avg": round(sum(p.get(k, 0) for p in points) / len(points), 2),
                    }
                    for k in keys
                },
                "points": [{**p, "timestamp": p["timestamp"].isoformat()} for p in points[::step]],
            }

    def search_logs(
        self, service: str | None, level: str | None, contains: str | None, minutes: int, limit: int
    ) -> dict[str, Any]:
        with self._lock:
            self.advance(datetime.now(UTC))
            if service and service not in self.services:
                raise LabError("unknown_service", f"No service named {service}", 404)
            since = self.now - timedelta(minutes=minutes)
            needle = (contains or "").lower()
            hits = [
                e
                for e in self.logs
                if e["timestamp"] >= since
                and (not service or e["service"] == service)
                and (not level or e["level"] == level)
                and (
                    not needle
                    or needle in e["message"].lower()
                    or needle in str(e.get("exception", "")).lower()
                )
            ]
            hits.sort(key=lambda e: e["timestamp"], reverse=True)
            return {
                "total": len(hits),
                "entries": [{**e, "timestamp": e["timestamp"].isoformat()} for e in hits[:limit]],
            }

    def new_logs(self, after: str | None) -> tuple[list[dict[str, Any]], str | None]:
        """Log lines since the marker from the previous call. A reset starts a new history, which is sent again."""
        with self._lock:
            self.advance(datetime.now(UTC))
            history, _, seen = (after or "").partition("/")
            start = int(seen) if history == self._history else 0
            fresh = [e for e in self.logs if int(e["id"].removeprefix("log-")) > start]
            return fresh, f"{self._history}/{self._log_seq}"

    def deployments(self, name: str) -> dict[str, Any]:
        with self._lock:
            s = self.service(name)
            return {
                "service": name,
                "current_version": s.version,
                "history": [
                    {
                        "version": d.version,
                        "deployed_at": d.deployed_at.isoformat(),
                        "author": d.author,
                        "summary": d.summary,
                    }
                    for d in reversed(s.deployments)
                ],
            }

    def config(self, name: str) -> dict[str, Any]:
        with self._lock:
            s = self.service(name)
            return {"service": name, "values": dict(s.config), "changes": list(reversed(s.config_changes))}

    def containers(self, name: str) -> dict[str, Any]:
        with self._lock:
            s = self.service(name)
            m = s.metrics[-1]
            return {
                "service": name,
                "containers": [
                    {
                        "name": f"{name}-{i + 1}",
                        "state": "running",
                        "restarts": s.restarts,
                        "started_at": s.started_at.isoformat(),
                        "cpu_percent": m["cpu_percent"],
                        "memory_percent": m["memory_percent"],
                    }
                    for i in range(s.replicas)
                ],
            }

    # -- actions -----------------------------------------------------------------------------------------------

    def _operable(self, name: str) -> Service:
        s = self.service(name)
        if s.kind == "external":
            raise LabError(
                "not_operable", f"{name} is run by a third party and cannot be changed from here", 409
            )
        return s

    def _record(self, action: str, s: Service, detail: str, actor: str, **changes: Any) -> dict[str, Any]:
        entry = {
            "action": action,
            "service": s.name,
            "detail": detail,
            "actor": actor,
            "applied_at": datetime.now(UTC).isoformat(),
            **changes,
        }
        self.actions.append(entry)
        return entry

    def _restart(self, s: Service) -> None:
        s.started_at, s.pool_in_use, s.restarts = self.now, 0.0, s.restarts + 1
        if s.name == "auth-service":
            self._fetch_jwks(s)

    def restart(self, name: str, actor: str) -> dict[str, Any]:
        with self._lock:
            s = self._operable(name)
            self._restart(s)
            self._log(s, "INFO", "Rolling restart completed", event="restart")
            return self._record("restart_service", s, f"Restarted {s.replicas} replicas of {name}", actor)

    def rollback(self, name: str, actor: str, target: str | None = None) -> dict[str, Any]:
        with self._lock:
            s = self._operable(name)
            if len(s.deployments) < 2:
                raise LabError("no_previous_version", f"{name} has no earlier version to roll back to", 409)
            before = s.version
            previous = next((d for d in reversed(s.deployments[:-1]) if target in (None, d.version)), None)
            if previous is None:
                raise LabError("unknown_version", f"{name} has no recorded version {target}", 404)
            s.deployments.append(Deployment(previous.version, self.now, actor, f"Rollback from {before}"))
            self._restart(s)
            self._log(s, "INFO", f"Rolled back from {before} to {previous.version}", event="deployment")
            return self._record(
                "rollback_deployment",
                s,
                f"Rolled {name} back from {before} to {previous.version}",
                actor,
                before=before,
                after=previous.version,
            )

    def scale(self, name: str, replicas: int, actor: str) -> dict[str, Any]:
        with self._lock:
            s = self._operable(name)
            if not 1 <= replicas <= s.max_replicas:
                raise LabError("out_of_range", f"{name} can run between 1 and {s.max_replicas} replicas", 422)
            before, s.replicas = s.replicas, replicas
            self._log(s, "INFO", f"Scaled from {before} to {replicas} replicas", event="scale")
            return self._record(
                "scale_service",
                s,
                f"Scaled {name} from {before} to {replicas} replicas",
                actor,
                before=before,
                after=replicas,
            )

    def _set_config(self, name: str, key: str, value: Any, actor: str, reason: str) -> dict[str, Any]:
        s = self.services[name]
        before = s.config[key]
        s.config[key] = value
        change = {
            "key": key,
            "before": before,
            "after": value,
            "author": actor,
            "reason": reason,
            "changed_at": self.now.isoformat(),
        }
        s.config_changes.append(change)
        self._log(s, "INFO", f"Configuration changed: {key} from {before} to {value}", event="config_change")
        return change

    def update_config(self, name: str, key: str, value: Any, actor: str) -> dict[str, Any]:
        with self._lock:
            s = self._operable(name)
            if key not in s.config:
                raise LabError("unknown_key", f"{name} has no setting named {key}", 404)
            current = s.config[key]
            try:
                if isinstance(current, bool):
                    if str(value).lower() not in ("true", "false"):
                        raise ValueError
                    value = str(value).lower() == "true"
                elif isinstance(current, int):
                    value = int(value)
                    if value <= 0:
                        raise ValueError
            except (TypeError, ValueError):
                raise LabError("bad_value", f"{value!r} is not valid for {key}", 422) from None
            change = self._set_config(name, key, value, actor, "Changed through operations API")
            self._restart(s)
            return self._record(
                "update_service_config",
                s,
                f"Set {key} on {name} to {value}",
                actor,
                before=change["before"],
                after=value,
            )
