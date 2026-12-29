"""Permissions and the four roles. This file is the source, the database copy is refreshed at start-up."""

from __future__ import annotations

from app.models.enums import RoleName

PERMISSIONS: dict[str, str] = {
    "incidents:read": "Read incidents and investigations",
    "incidents:write": "Create incidents, edit them and comment",
    "workflows:run": "Start, resume and cancel investigations",
    "approvals:read": "See approval requests",
    "approvals:decide": "Approve or reject sensitive actions",
    "knowledge:read": "Search and read documents",
    "knowledge:write": "Upload and delete documents, rebuild the index",
    "integrations:read": "See integrations and tools",
    "integrations:write": "Change which adapter serves a capability",
    "audit:read": "Read the audit log",
    "users:manage": "Create users and change roles",
    "tools:observe": "Query logs, metrics and health",
    "tools:infrastructure": "Read service status, deployments, configuration and containers",
    "projects:write": "Add and change code projects",
    "code:run": "Run a project's code in the sandbox",
    "actions:pull_request": "Request a pull request with a fix",
    "actions:restart": "Request a service restart",
    "actions:rollback": "Request a deployment rollback",
    "actions:configure": "Request a configuration change",
    "actions:scale": "Request a change of replica count",
}

_VIEWER = {
    "incidents:read",
    "approvals:read",
    "knowledge:read",
    "integrations:read",
    "tools:observe",
    "tools:infrastructure",
}
_TESTER = _VIEWER | {"incidents:write", "workflows:run", "code:run", "actions:pull_request"}
_OPERATOR = _TESTER | {
    "approvals:decide",
    "knowledge:write",
    "audit:read",
    "actions:restart",
    "actions:rollback",
    "actions:configure",
    "actions:scale",
}

ROLES: dict[RoleName, tuple[str, set[str]]] = {
    RoleName.ADMIN: ("Full access, including users and integrations", set(PERMISSIONS)),
    RoleName.OPERATOR: ("Runs investigations and decides on approvals", _OPERATOR),
    RoleName.TESTER: ("Reports bugs and has them reproduced, approves nothing", _TESTER),
    RoleName.VIEWER: ("Reads everything operational, changes nothing", _VIEWER),
}
