"""Permissions and the three roles. This file is the source, the database copy is refreshed at start-up."""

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
_OPERATOR = _VIEWER | {
    "incidents:write",
    "workflows:run",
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
    RoleName.VIEWER: ("Reads everything operational, changes nothing", _VIEWER),
}
