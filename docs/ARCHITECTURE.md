# OpsPilot architecture

OpsPilot takes an IT incident and works it the way an on-call engineer would: triage it, gather evidence from
logs, infrastructure and documentation, rank root causes, propose a fix, wait for a person to approve it, apply
it, and check whether it worked.

## System context

```mermaid
flowchart LR
  UI[React console] -->|REST + WebSocket| API[FastAPI]
  API --> ENG[Workflow engine<br/>LangGraph]
  ENG --> AG[Seven agents]
  AG --> LLM[LLM router]
  LLM --> G[Gemini]
  LLM --> N[NVIDIA NIM]
  LLM --> M[Rule-based mock]
  AG -->|proposed calls| EX[Tool executor<br/>validate, authorise, audit]
  EX --> AD[Integration adapters]
  AD --> LAB[Demo lab simulator]
  AD --> LIVE[Jira, Loki, Prometheus, Kubernetes, HTTP]
  EX --> RAG[RAG search]
  API --> PG[(PostgreSQL + pgvector)]
  ENG -->|checkpoints| PG
  RAG --> PG
  API --> R[(Redis<br/>pub/sub, rate limits, sessions)]
```

| Layer | Package | Rule |
|---|---|---|
| HTTP and WebSocket | `app/api` | Parses, authorises, delegates. No business logic. |
| Business services | `app/services` | Own transactions. No knowledge of HTTP. |
| Orchestration | `app/orchestration` | Owns control flow. The only code that decides which agent runs next. |
| Agents | `app/agents` | Turn context into structured output. Never touch the database or an adapter. |
| Tools | `app/tools` | The only route from a model to a side effect. |
| Integrations | `app/integrations` | One interface per capability, with simulated and live adapters. |
| LLM | `app/llm` | Provider-independent interface plus retry, quota and fallback policy. |
| RAG | `app/rag` | Extraction, chunking, local embedding, hybrid search. |

## Workflow

```mermaid
stateDiagram-v2
  [*] --> intake
  intake --> triage
  triage --> plan
  plan --> log_agent
  plan --> infra_agent
  plan --> knowledge_agent
  log_agent --> aggregate
  infra_agent --> aggregate
  knowledge_agent --> aggregate
  aggregate --> root_cause
  root_cause --> plan: evidence gaps and rounds left
  root_cause --> remediation
  remediation --> approval: sensitive action proposed
  remediation --> incident_update: nothing to execute
  approval --> baseline: approved
  baseline --> execute
  approval --> incident_update: rejected or expired
  execute --> verify
  verify --> root_cause: not recovered and attempts left
  verify --> incident_update: resolved or escalated
  incident_update --> report
  report --> [*]
```

`baseline` measures the service right before the change, so the result can be compared with it. Agents never call each other. Each one reads typed state, returns typed state, and the graph routes.

- **Shared state** is `WorkflowState` in `app/orchestration/state.py`. Parallel branches write to reducer fields, so
  they cannot overwrite each other.
- **Checkpoints** are written to PostgreSQL after every step by LangGraph's saver, in the `langgraph` schema.
  `workflow_checkpoints` indexes them for the API.
- **Bounds**: maximum tool calls per agent, investigation rounds, remediation attempts, a timeout per node and one
  for the whole workflow. All are settings.
- **Pause**: if every configured LLM provider is out of quota or unavailable, the workflow moves to `paused` with the
  reason. Resuming continues from the last checkpoint and does not repeat finished branches.
- **Recovery**: running workflows hold a heartbeat lease. If a process dies, the next one to start takes over
  workflows whose lease has expired.

## Agent contracts

| Agent | Tools it may call | Output |
|---|---|---|
| Incident Triage | none | `TriageReport` |
| Log Investigation | logs, error details | `Findings` |
| Infrastructure Health | metrics, status, health, dependencies, deployments, containers, config changes | `Findings` |
| Knowledge Retrieval | document search, chunk, previous resolutions | `Findings` |
| Root Cause Analysis | none | `RootCauseReport` |
| Remediation Planning | none; may only name registered actions. The workflow reads the current version, settings and replicas for it | `RemediationProposal` |
| Verification | the read-only infrastructure and log tools | `VerificationReport` |

### Facts, observations, hypotheses, outcomes

These four are different types and are never merged:

| Kind | Meaning | Who sets it |
|---|---|---|
| Fact | A quote that the backend found, word for word, in a recorded tool result | Backend check |
| Observation | An agent's reading of one or more recorded tool results | Agent, with checked references |
| Hypothesis | A possible cause with supporting and contradicting evidence | Root Cause agent |
| Outcome | What measurements showed after an action ran | Backend health comparison |

If an agent quotes text that is not in the tool result it cites, the backend downgrades the item to an observation. If the
reference itself does not exist, the item is dropped. Both are recorded. Confidence is capped by how many independent kinds of
evidence support a hypothesis, so a single log line can never produce a high-confidence cause.

## Security boundaries

1. **The model is untrusted.** It can only propose a tool name and arguments. Logs, tickets and documents are also
   untrusted, because anyone who can write to them can try to instruct the model.
2. **The executor decides.** In order: is the tool registered, is it on this agent's allowlist, do the arguments
   validate, does the *person who started the workflow* hold the permission, and is there a valid approval.
3. **Approvals are bound to exact arguments.** An approval stores a hash of tool name plus arguments, expires, can be used
   once, and cannot be granted by the person who started the investigation.
4. **No free-form execution.** There is no shell, SQL or URL tool. Health checks use addresses from the service
   catalogue only.
5. **Secrets stay in the environment.** The database and API expose only whether a credential is present.
6. **The audit table is append-only**, enforced by a database trigger.

| Risk | Examples | Gate |
|---|---|---|
| `read_only` | search logs, API health, read incidents, search documents | permission |
| `low_risk` | ticket comment, incident metadata, status | permission |
| `sensitive` | restart, roll back, change configuration, scale | permission and approval |

## LLM providers

`LLMProvider` has `generate`, `generate_structured`, `generate_with_tools`, `embed`, `health_check` and `get_model_info`.
Agents only see `LLMRouter`, which adds retry with backoff and jitter, honours provider retry headers, records every call,
and applies the fallback policy. See [LLM_PROVIDERS.md](LLM_PROVIDERS.md).

## Data model

```mermaid
erDiagram
  roles ||--o{ users : has
  roles }o--o{ permissions : grants
  services ||--o{ incidents : affected
  services }o--o{ services : depends_on
  users ||--o{ incidents : reports
  incidents ||--o{ incident_comments : has
  incidents ||--o{ workflows : investigated_by
  workflows ||--o{ workflow_checkpoints : has
  workflows ||--o{ workflow_events : emits
  workflows ||--o{ agent_executions : runs
  agent_executions ||--o{ llm_calls : makes
  agent_executions ||--o{ tool_executions : makes
  tool_definitions ||--o{ tool_executions : defines
  tool_executions ||--o{ investigation_evidence : supports
  workflows ||--o{ root_cause_hypotheses : has
  root_cause_hypotheses }o--o{ investigation_evidence : cites
  workflows ||--o{ remediation_plans : has
  remediation_plans ||--o{ remediation_actions : contains
  remediation_actions ||--o| approval_requests : needs
  approval_requests ||--o| approval_decisions : receives
  approval_requests ||--o| tool_executions : authorises
  knowledge_documents ||--o{ document_chunks : split_into
  document_chunks ||--o{ chunk_embeddings : embedded_as
  embedding_indexes ||--o{ chunk_embeddings : groups
  users ||--o{ audit_events : acts
```

`integration_configurations` stands alone. All keys are UUIDs, except event sequence numbers, which must be ordered.

## Demo lab

The demo environment is a separate service, `infra/demo-lab`, that simulates a small estate of services with real
state: connection pools, signing keys, CPU saturation. Metrics and logs are computed from that state. A fault
changes the state, an approved action changes it again, and the wrong action does not fix it. OpsPilot reaches it over HTTP
through the same adapter interfaces as the live systems, and every result is labelled `simulated`.

## Known limits

- The workflow engine runs inside the API process. Several API processes are safe because of leases, but heavy
  use would call for a separate worker.
- Confidence rules are simple caps, not a statistical calibration.
- Free LLM tiers have low request limits. A full investigation makes roughly 15 to 30 calls.
