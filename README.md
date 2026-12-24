# OpsPilot

[![CI](https://github.com/MuthuVarshith/OpsPilot-Enterprise-Agentic-AI-Operations-Platform/actions/workflows/ci.yml/badge.svg)](https://github.com/MuthuVarshith/OpsPilot-Enterprise-Agentic-AI-Operations-Platform/actions/workflows/ci.yml)

OpsPilot works an IT incident the way an on-call engineer would. Seven AI agents triage the ticket, collect evidence from logs, metrics and documents, rank possible causes and propose a fix. A second person approves it, OpsPilot applies it, and then measures whether the service recovered.

[![Demo: an incident is investigated, approved by a second person, fixed and verified](docs/demo.gif)](docs/demo.mp4)

**[Watch the full demo](docs/demo.mp4)** (1 min 32 s, no sound). It shows all three demo incidents in the running application. The services in it are simulated and the AI is the built-in rule engine, as the labels on screen say. The wait for the health checks in the first incident plays at 4 times the speed.

## Try it

You need Docker with Compose. No API key is needed.

```bash
git clone https://github.com/MuthuVarshith/OpsPilot-Enterprise-Agentic-AI-Operations-Platform.git
cd OpsPilot-Enterprise-Agentic-AI-Operations-Platform
docker compose up --build
```

Open http://localhost:8080 and sign in as `operator@opspilot.example` with the password `opspilot-demo`. Press **Start scenario** on the overview. When the fix needs approval, sign in as `approver@opspilot.example` in a private window and approve it. The [demo walkthrough](docs/DEMO.md) covers all three scenarios.

The first build downloads PyTorch (CPU) and, on first start, the embedding model. For a small image without either, put this in `.env` first:

```
INSTALL_EMBEDDINGS=false
EMBEDDING_BACKEND=hashing
```

## Screenshots

| | |
|---|---|
| ![Operations overview](docs/images/overview.png) Overview: open incidents, service health and the demo scenarios | ![Investigation waiting for approval](docs/images/investigating.png) An investigation waits for a second person. Each mark on the timeline is a tool call |
| ![Approval request](docs/images/approvals.png) The approver sees the exact change, the expected result and the risk | ![Measured result in the dark theme](docs/images/result-dark.png) The result is measured before and after the fix. Dark theme |
| ![Finished investigation](docs/images/workspace.png) A finished investigation with its full timeline | ![Knowledge base](docs/images/knowledge.png) Runbooks and past incidents that the agents search and cite |

## What is real and what is simulated

| Part | In the default setup |
|---|---|
| Workflow, permissions, approvals, audit, search, verification | Real |
| Services, logs, metrics, faults and fixes | Simulated by the [demo lab](infra/demo-lab), a separate service with its own state. Marked **Simulated** in the interface |
| AI answers | A built-in rule engine, marked **Mock AI**. It reads the same tool results as a model would. [Add a free Gemini or NVIDIA key](docs/LLM_PROVIDERS.md) to use a real model |

## What makes it more than a chat over logs

- **A model cannot act by itself.** It names a tool and arguments. The executor checks the tool list, the arguments, the permissions of the person behind the run, and an approval that is bound to those exact arguments, expires, and works once.
- **Claims are checked.** A quote that is really in a tool result becomes a fact. Otherwise it stays an observation, and a reference to a result that does not exist is dropped. Confidence is capped by the number of independent kinds of measurement.
- **Recovery is measured, not declared.** The outcome comes from health checks before and after the fix. An agent that says "recovered" cannot override them.
- **Runs survive failures.** State is saved in PostgreSQL after each step. An investigation continues after a restart, after a quota pause, or on another process.
- **No paid service.** Models without a free tier are refused, and embeddings run locally.

## Stack

Python 3.12, FastAPI, LangGraph, SQLAlchemy 2, PostgreSQL with pgvector, Redis. React 19, TypeScript, Vite, Tailwind, Radix with shadcn-style components, TanStack Query, Recharts. OpenTelemetry and structured logs.

## Documentation

| | |
|---|---|
| [Architecture](docs/ARCHITECTURE.md) | Layers, workflow, security boundaries, data model |
| [Agents](docs/AGENTS.md) | What each agent sees, may do and returns |
| [Search](docs/RAG.md) | Ingestion, index versions, retrieval, citations |
| [LLM providers](docs/LLM_PROVIDERS.md) | Gemini, NVIDIA, fallback and free-tier rules |
| [Integrations](docs/INTEGRATIONS.md) | Jira, Loki, Prometheus, Kubernetes, HTTP health |
| [API](docs/API.md) | Endpoints, errors, live events |
| [Running it](docs/DEPLOYMENT.md) | Docker, settings, production checklist |
| [Demo walkthrough](docs/DEMO.md) | The three scenarios, step by step |

## Development

```bash
docker run -d --name ops-pg -p 5432:5432 -e POSTGRES_USER=opspilot -e POSTGRES_PASSWORD=opspilot pgvector/pgvector:pg17
docker run -d --name ops-redis -p 6379:6379 redis:7-alpine

cd backend
uv venv && uv pip install -r requirements.lock --group dev && source .venv/bin/activate
alembic upgrade head
(cd ../infra/demo-lab && uvicorn demolab.main:app --port 8100) &
EMBEDDING_BACKEND=hashing uvicorn app.main:create_app --factory --port 8000 &

cd ../frontend && npm ci && npm run dev      # http://localhost:5173
```

```bash
cd backend && pytest -n 4 && ruff check . && mypy app     # uses its own database, opspilot_test
cd frontend && npm test && npm run typecheck
cd frontend && npx playwright install chromium && E2E_URL=http://localhost:8080 npm run e2e
```

## What has been tested

On 24 December 2026, on one Linux machine:

| Check | Result |
|---|---|
| Backend tests with PostgreSQL, Redis and the demo lab | 117 passed |
| Interface unit tests | 17 passed |
| Browser tests against the Docker Compose stack with default settings, including all three scenarios from start to verified fix | 10 passed |
| Local embedding model | Runs in the container. Similarity floor set with 16 queries, see [Search](docs/RAG.md) |
| Loki and Prometheus adapters against real servers | One full investigation completed |

Not tested, because no accounts or keys were available: Gemini and NVIDIA with a real key, Jira Cloud, and a Kubernetes cluster. Their adapters are only tested against recorded message formats. The quality of a real model's reasoning has therefore not been measured. Test coverage has not been measured either.

## Not done

- No single sign-on. Accounts are local, with three fixed roles.
- The workflow engine runs inside the API process. Several API processes can run side by side, but there is no separate worker.
- Scanned PDFs are refused, because there is no OCR.

## License

MIT, see [LICENSE](LICENSE).
