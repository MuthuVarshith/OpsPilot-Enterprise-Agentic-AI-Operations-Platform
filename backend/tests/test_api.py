from __future__ import annotations

import asyncio
import uuid

import pytest
import uvicorn
import websockets
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.container import Container
from app.core.config import Settings
from app.main import create_app
from app.models import Incident, User
from app.services.seed import seed_first_admin
from tests.conftest import PASSWORD, Api, Start, add_user, client_for, running, signed_in

NEW = {"title": "Printer on fire", "description": "Smoke is coming out of the printer"}


async def test_sign_in_and_sessions(container: Container):
    client = client_for(container)
    wrong = await client.fails(
        401, "POST", "/auth/login", json={"email": "admin@opspilot.example", "password": "nope"}
    )
    unknown = await client.fails(
        401, "POST", "/auth/login", json={"email": "ghost@opspilot.example", "password": "nope"}
    )
    assert wrong["message"] == unknown["message"]
    reply = await client.post("/auth/login", json={"email": "ADMIN@opspilot.example", "password": PASSWORD})
    cookie = reply.headers["set-cookie"]
    assert "HttpOnly" in cookie and "SameSite=strict" in cookie
    assert "refresh" not in reply.json()
    old = client.cookies["opspilot_refresh"]
    fresh = await client.ok("POST", "/auth/refresh")
    assert fresh["user"]["role"] == "admin"
    stolen = client_for(container)
    stolen.cookies.set("opspilot_refresh", old, path="/api/v1/auth")
    await stolen.fails(401, "POST", "/auth/refresh")  # a refresh token works once
    await client.ok("POST", "/auth/logout")
    await client.fails(401, "POST", "/auth/refresh")


async def test_tokens_are_checked(container: Container):
    client = client_for(container)
    for header in ("", "Bearer nonsense", "Bearer " + await container.tokens.issue_refresh(uuid.uuid4())):
        await client.fails(401, "GET", "/incidents", headers={"Authorization": header} if header else {})


@pytest.mark.parametrize(
    ("method", "path", "role_ok"),
    [
        ("GET", "/incidents", "viewer"),
        ("GET", "/approvals", "viewer"),
        ("GET", "/integrations", "viewer"),
        ("GET", "/tools", "viewer"),
        ("GET", "/metrics/overview", "viewer"),
        ("GET", "/services", "viewer"),
        ("GET", "/system", "viewer"),
        ("GET", "/knowledge/index", "viewer"),
        ("GET", "/audit-logs", "operator"),
        ("GET", "/users", "admin"),
        ("POST", "/system/llm-check", "admin"),
    ],
)
async def test_role_matrix(
    method, path, role_ok, viewer: Api, operator: Api, admin: Api, container: Container
):
    order = ["viewer", "operator", "admin"]
    for role, api in zip(order, (viewer, operator, admin), strict=True):
        reply = await api.request(method, path)
        allowed = order.index(role) >= order.index(role_ok)
        assert reply.status_code == (200 if allowed else 403), f"{role} {path}: {reply.text}"
    await client_for(container).fails(401, method, path)


async def test_viewer_cannot_change_anything(viewer: Api, operator: Api):
    incident = await operator.ok("POST", "/incidents", json=NEW)
    for method, path, body in [
        ("POST", "/incidents", NEW),
        ("PATCH", f"/incidents/{incident['id']}", {"severity": "low"}),
        ("POST", f"/incidents/{incident['id']}/comments", {"body": "x"}),
        ("POST", f"/incidents/{incident['id']}/investigate", None),
        ("POST", "/demo/scenarios/http-500/start", None),
        ("POST", "/knowledge/index/rebuild", None),
    ]:
        await viewer.fails(403, method, path, json=body)


async def test_role_changes_apply_at_once(admin: Api, container: Container):
    user, user_id = await add_user(admin, container, "operator")
    await user.ok("GET", "/audit-logs")
    await admin.ok("PATCH", f"/users/{user_id}", json={"role": "viewer"})
    await user.fails(403, "GET", "/audit-logs")
    me = await admin.ok("GET", "/auth/me")
    await admin.fails(409, "PATCH", f"/users/{me['id']}", json={"role": "viewer"})


async def test_incident_life_cycle(operator: Api):
    incident = await operator.ok(
        "POST", "/incidents", json={**NEW, "service": "orders-api", "severity": "low"}
    )
    assert incident["reference"].startswith("INC-") and incident["status"] == "open"
    path = f"/incidents/{incident['id']}"
    await operator.ok("POST", f"{path}/comments", json={"body": "Called facilities"})
    assert (await operator.ok("GET", f"{path}/comments"))[0]["body"] == "Called facilities"
    changed = await operator.ok(
        "PATCH", path, json={"severity": "high", "status": "resolved", "resolution": "Extinguished"}
    )
    assert (changed["severity"], changed["status"], changed["resolution"]) == (
        "high",
        "resolved",
        "Extinguished",
    )
    assert changed["resolved_at"]
    assert (await operator.ok("PATCH", path, json={"status": "open"}))["resolved_at"] is None
    await operator.fails(422, "PATCH", path, json={"title": None})
    await operator.fails(422, "PATCH", path, json={"service": "no-such-service"})
    await operator.fails(404, "GET", f"/incidents/{uuid.uuid4()}")


async def test_pagination_filters_and_search(operator: Api):
    marker = uuid.uuid4().hex[:8]
    for i in range(5):
        await operator.ok(
            "POST",
            "/incidents",
            json={
                "title": f"{marker} number {i} 100%",
                "description": "Some description",
                "severity": "low" if i % 2 else "high",
            },
        )
    first = await operator.ok("GET", "/incidents", params={"q": marker, "limit": 2})
    second = await operator.ok("GET", "/incidents", params={"q": marker, "limit": 2, "offset": 2})
    assert first["total"] == 5 and len(first["items"]) == 2
    assert not {i["id"] for i in first["items"]} & {i["id"] for i in second["items"]}
    assert (await operator.ok("GET", "/incidents", params={"q": marker, "severity": "low"}))["total"] == 2
    assert (await operator.ok("GET", "/incidents", params={"q": "%_%_%"}))[
        "total"
    ] == 0  # wildcards are plain text
    assert (await operator.ok("GET", "/incidents", params={"q": first["items"][0]["reference"]}))[
        "total"
    ] == 1
    await operator.fails(422, "GET", "/incidents", params={"limit": 1000})


async def test_errors_have_one_shape(operator: Api, container: Container):
    error = await operator.fails(
        422, "POST", "/incidents", json={"title": "x", "description": "too short", "admin": True}
    )
    assert error["code"] == "invalid_input" and error["correlation_id"]
    assert {d["field"] for d in error["details"]} == {"title", "description", "admin"}
    reply = await client_for(container).post(
        "/auth/login", json={"email": "a" * 400, "password": "my-secret"}
    )
    assert reply.status_code == 422 and "my-secret" not in reply.text
    assert (await operator.fails(404, "GET", "/nothing-here"))["code"] == "not_found"
    reply = await operator.get("/incidents", headers={"X-Correlation-ID": "my-trace-0001"})
    assert reply.headers["x-correlation-id"] == "my-trace-0001"


async def test_running_tools_by_hand(operator: Api, viewer: Api):
    done = await viewer.ok(
        "POST", "/tools/check_api_health/run", json={"arguments": {"service": "orders-db"}}
    )
    assert done["ok"] and done["mode"] == "simulated"
    error = await operator.fails(
        403, "POST", "/tools/restart_service/run", json={"arguments": {"service": "orders-api"}}
    )
    assert error["code"] == "approval_required"


async def test_rate_limits(lab_app, container: Container):
    async with running(lab_app, api_rate_limit=5, login_rate_limit=3) as c:
        api = await signed_in(c, "viewer")
        codes = [(await api.get("/auth/me")).status_code for _ in range(12)]
        assert 429 in codes
        body = {"email": f"{uuid.uuid4().hex}@x.co", "password": "x"}
        replies = [await client_for(c).post("/auth/login", json=body) for _ in range(8)]
        limited = [r for r in replies if r.status_code == 429]
        assert limited and int(limited[0].headers["retry-after"]) <= 60


async def test_metrics_come_from_saved_runs(start: Start, operator: Api):
    before = await operator.ok("GET", "/metrics/overview")
    w = await start("http-500")
    after = await operator.ok("GET", "/metrics/overview")
    assert after["tools"]["calls"] == before["tools"]["calls"] + len(w["tools"])
    runs = lambda m: sum(a["runs"] for a in m["agents"])
    assert runs(after) == runs(before) + len(w["agents"])
    assert after["approvals"]["pending"] == before["approvals"]["pending"] + 1
    assert all(
        x["input_tokens"] is None for x in after["llm"] if x["mocked"]
    )  # the mock uses no tokens, so none are shown


async def test_websocket_replays_then_follows(container: Container, start: Start, approver: Api):
    w = await start("http-500")
    app = create_app(container.settings, container)
    server = uvicorn.Server(uvicorn.Config(app, port=0, log_level="error", lifespan="off"))
    app.state.container = container
    task = asyncio.create_task(server.serve())
    while not server.started:  # noqa: ASYNC110
        await asyncio.sleep(0.02)
    port = server.servers[0].sockets[0].getsockname()[1]
    url = f"ws://127.0.0.1:{port}/api/v1/workflows/{w['id']}/stream"
    token = approver.headers["Authorization"].removeprefix("Bearer ")
    try:
        async with websockets.connect(url) as bad:
            await bad.send('{"token": "wrong"}')
            with pytest.raises(websockets.ConnectionClosed):
                await bad.recv()
        with pytest.raises(websockets.InvalidStatus):
            async with websockets.connect(url, origin="https://evil.example"):
                pass
        import json

        async with websockets.connect(url) as ws:
            await ws.send(json.dumps({"token": token, "after": 0}))
            seen: list[dict] = []
            async with asyncio.timeout(20):
                while not (
                    seen
                    and seen[-1]["type"] == "workflow.status"
                    and seen[-1]["payload"]["status"] == "waiting_approval"
                ):
                    seen.append(json.loads(await ws.recv()))
                request = next(a for a in w["approvals"] if a["status"] == "pending")
                await approver.ok("POST", f"/approvals/{request['id']}/approve", json={})
                while seen[-1]["type"] != "workflow.status" or seen[-1]["payload"]["status"] != "completed":
                    seen.append(json.loads(await ws.recv()))
        numbers = [e["seq"] for e in seen if "seq" in e]
        assert len(numbers) == len(set(numbers))
        assert {"approval.decided", "verification.finished", "report.ready"} <= {e["type"] for e in seen}
    finally:
        server.should_exit = True
        await task


async def test_database_constraints(container: Container, admin: Api):
    me = uuid.UUID((await admin.ok("GET", "/auth/me"))["id"])
    for bad in ({"status": "exploded"}, {"severity": "huge"}, {"service_id": uuid.uuid4()}):
        with pytest.raises(IntegrityError):
            async with container.db.session() as s:
                s.add(Incident(title="t", description="d", reporter_id=me, **bad))
    with pytest.raises(IntegrityError):
        async with container.db.session() as s:
            admin_row = await s.get_one(User, me)
            s.add(
                User(
                    email="Admin@OpsPilot.example",
                    full_name="x",
                    password_hash="x",
                    role_id=admin_row.role_id,
                )
            )


def test_production_refuses_weak_settings():
    for bad in ({}, {"jwt_secret": "short", "cookie_secure": True}, {"jwt_secret": "x" * 40}):
        with pytest.raises(ValueError, match="production"):
            Settings(_env_file=None, environment="production", **bad)
    Settings(_env_file=None, environment="production", jwt_secret="x" * 40, cookie_secure=True)


async def test_service_catalogue_is_managed_by_admins(admin: Api, operator: Api):
    body = {"kind": "api", "description": "Sends mail", "owner_team": "core", "depends_on": ["orders-db"]}
    path = "/services/mail-api-test"
    assert (await operator.request("PUT", path, json=body)).status_code == 403
    for bad in (
        {"depends_on": ["nope"]},
        {"depends_on": ["mail-api-test"]},
        {"health_url": "file:///etc/passwd"},
    ):
        assert (await admin.request("PUT", path, json={**body, **bad})).status_code in (400, 422)
    await admin.ok("PUT", path, json=body)
    await admin.ok(
        "PUT", path, json={**body, "owner_team": "platform", "health_url": "https://mail.example/healthz"}
    )
    saved = next(x for x in (await admin.ok("GET", "/services"))["items"] if x["name"] == "mail-api-test")
    assert saved["owner_team"] == "platform"
    assert saved["depends_on"] == ["orders-db"]


async def test_first_admin_is_created_once(container: Container):
    settings = container.settings.model_copy(
        update={"admin_email": "root@example.com", "seed_password": SecretStr("a long password")}
    )
    await seed_first_admin(container.db, settings)  # accounts exist, so nothing happens
    async with container.db.session() as s:
        assert await s.scalar(select(User.id).where(User.email == "root@example.com")) is None
