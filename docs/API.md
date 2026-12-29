# API

All paths start with `/api/v1`. The running API serves its schema at `/api/openapi.json` and an interactive page at `/api/docs`.

## Signing in

`POST /auth/login` returns a 30-minute access token and sets an HttpOnly refresh cookie. Send the token as `Authorization: Bearer ...`. `POST /auth/refresh` returns a new token. Each refresh cookie works once, and using an old one again ends the session.

```bash
TOKEN=$(curl -s localhost:8080/api/v1/auth/login -H 'Content-Type: application/json' \
  -d '{"email":"operator@opspilot.example","password":"opspilot-demo"}' | jq -r .access_token)
curl -s -X POST -H "Authorization: Bearer $TOKEN" 'localhost:8080/api/v1/demo/scenarios/http-500/start?investigate=true'
```

## Endpoints

| Call | Permission | Purpose |
|---|---|---|
| `POST /auth/login`, `/auth/refresh`, `/auth/logout`, `GET /auth/me` | none | Session |
| `GET`, `POST /users`, `PATCH /users/{id}` | `users:manage` | Accounts and roles |
| `GET /incidents` | `incidents:read` | Filters: `kind` (`incident` or `bug`), `status`, `severity`, `incident_type`, `service`, `q` |
| `POST /incidents`, `PATCH /incidents/{id}` | `incidents:write` | Report, edit |
| `GET`, `POST /incidents/{id}/comments` | read, `incidents:write` | Comments |
| `POST /incidents/{id}/investigate` | `workflows:run` | Starts the agents, returns `workflow_id`. Only one run at a time per incident |
| `GET /projects`, `/sandbox`, `/bugs/samples` | `incidents:read` | Code that bug tickets can be about, whether it can be run, example tickets |
| `POST /projects`, `PUT /projects/{id}` | `projects:write` | `name`, `description`, `repository` (`owner/name`), `branch`, `subdirectory` |
| `POST /bugs` | `incidents:write` | `project_id`, `title`, `description`, `steps`, `expected`, `actual`. The ticket is then read, commented on and worked through `/incidents/{id}` |
| `GET /workflows`, `/workflows/{id}` | `incidents:read` | Everything the workspace shows. `bug_result` holds the result for a bug ticket |
| `GET /workflows/{id}/events`, `/checkpoints`, `/report` | `incidents:read` | Saved events, saved steps, Markdown report |
| `POST /workflows/{id}/cancel`, `/resume` | `workflows:run` | |
| `GET /approvals` | `approvals:read` | Filter: `status`. `obstacle` says why you cannot decide |
| `POST /approvals/{id}/approve`, `/reject` | `approvals:decide` | A reason is required to reject |
| `GET /knowledge/documents`, `/documents/{id}`, `/search`, `/index` | `knowledge:read` | |
| `POST /knowledge/documents`, `DELETE /knowledge/documents/{id}`, `POST /knowledge/index/rebuild` | `knowledge:write` | Upload is multipart: `file`, `category`, `source` |
| `GET /integrations`, `/tools`, `/services`, `/system` | see the schema | |
| `PATCH /integrations/{capability}`, `POST /integrations/{capability}/test`, `POST /system/llm-check` | admin | |
| `PUT /services/{name}` | admin | Adds or changes a service in the catalogue: `kind`, `description`, `owner_team`, `environment`, `health_url`, `depends_on` |
| `POST /tools/{name}/run` | that of the tool | Runs a tool by hand. Sensitive tools are refused here |
| `GET /audit-logs` | `audit:read` | Filters: `action`, `actor`, `outcome`, `workflow_id`, `since`, `until` |
| `GET /metrics/overview?days=7` | `incidents:read` | Numbers on the overview |
| `GET /demo/scenarios`, `POST /demo/scenarios/{id}/start`, `POST /demo/reset` | `workflows:run` to start | Only with `DEMO_MODE=true` |

Lists return `{"items", "total", "limit", "offset"}`.

## Errors

```json
{"error": {"code": "approval_expired", "message": "...", "details": null, "correlation_id": "..."}}
```

The message is written for people. Use `code` in programs, and the correlation id to find the request in the logs.

## Live events

Connect to `WS /workflows/{id}/stream` and send `{"token": "...", "after": 0}` first. The token is not part of the address, so it does not end up in logs. Saved events after that number come first, then new ones as they happen:

```json
{"seq": 41, "workflow_id": "...", "type": "tool.finished", "agent": "log_agent", "payload": {}, "created_at": "..."}
```

Types: `workflow.status`, `step.started`, `step.finished`, `agent.started`, `agent.note`, `agent.finished`, `tool.started`, `tool.finished`, `evidence.collected`, `evidence.rejected`, `hypotheses.ranked`, `plan.proposed`, `plan.refused`, `approval.decided`, `verification.check`, `verification.finished`, `report.ready`. `ping` keeps the connection open.

To continue after a break, send the last number you saw, minus a small overlap, and ignore repeats. Agents that work at the same time can save their events slightly out of order.
