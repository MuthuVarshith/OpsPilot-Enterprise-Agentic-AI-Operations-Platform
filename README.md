# OpsPilot

[![CI](https://github.com/MuthuVarshith/OpsPilot-Enterprise-Agentic-AI-Operations-Platform/actions/workflows/ci.yml/badge.svg)](https://github.com/MuthuVarshith/OpsPilot-Enterprise-Agentic-AI-Operations-Platform/actions/workflows/ci.yml)

OpsPilot works an IT incident the way an on-call engineer would. Seven AI agents triage the ticket, collect evidence from logs, metrics and documents, rank possible causes and propose a fix. A second person approves it, OpsPilot applies it, and then measures whether the service recovered.

It also works bug tickets from testers: it runs the project's code in a throwaway container, reproduces the bug with a test, shows the lines that cause it, and has a tested fix ready for an engineer to approve.

[![Demo: an incident is investigated, approved by a second person, fixed and verified](docs/demo.gif)](docs/demo.mp4)

**[Watch the full demo](docs/demo.mp4)** (1 min 58 s, no sound). It shows all three demo incidents in the running application, investigated by a real model, Gemini 3.5 Flash-Lite on a free key. The services are simulated, as the labels on screen say. Waiting is sped up, and the caption says by how much.

## Try it

You need Docker with Compose. No API key is needed.

```bash
git clone https://github.com/MuthuVarshith/OpsPilot-Enterprise-Agentic-AI-Operations-Platform.git
cd OpsPilot-Enterprise-Agentic-AI-Operations-Platform
docker compose up --build
```

Open http://localhost:8080 and sign in as `operator@opspilot.example` with the password `opspilot-demo`. Press **Start scenario** on the overview. When the fix needs approval, sign in as `approver@opspilot.example` in a private window and approve it. The [demo walkthrough](docs/DEMO.md) covers all three scenarios.

For a bug ticket, sign in as `tester@opspilot.example`, open **Bug tickets**, press **Report a bug** and fill in an example.

The first build downloads PyTorch (CPU) and, on first start, the embedding model. For a small image without either, put this in `.env` first:

```
INSTALL_EMBEDDINGS=false
EMBEDDING_BACKEND=hashing
```

## Screenshots

| | |
|---|---|
| ![Operations overview](docs/images/overview.png) Overview: open incidents, service health and the demo scenarios | ![Investigation waiting for approval](docs/images/workspace.png) An investigation waits for a second person. Each mark on the timeline is a tool call |
| ![Approval request](docs/images/approvals.png) The approver sees the exact change, the expected result and the risk | ![Measured result in the dark theme](docs/images/result-dark.png) The result is measured before and after the fix. Dark theme |
| ![Evidence with quotes](docs/images/investigating.png) Evidence with the exact quote from each tool result, and the result itself beside it | ![Knowledge base](docs/images/knowledge.png) Runbooks and past incidents that the agents search and cite |

| ![A bug fix waits for approval](docs/images/bug-approval.png) A tester's bug: the engineer sees the exact change and the test results before anything leaves OpsPilot | ![Bug reproduced](docs/images/bug-result.png) The same tests without and with the fix, the failing test and the lines it ran |

## Bug tickets that prove themselves

1. A tester writes the steps, what they expected and what happened, and picks the project.
2. OpsPilot runs the project's own tests, then writes a test from the ticket and runs it. It counts as reproduced only if the test fails in the project's code, twice, in the same way.
3. It shows the failing test, the error and the lines that the test ran.
4. It writes a fix and runs the new test and all existing tests again. A fix that breaks a passing test is turned down, and so is one that edits a test.
5. An engineer compares before and after and approves. Then a pull request opens, or a patch file if there is no GitHub token. OpsPilot has no code that merges.

If the bug does not happen, or the ticket says too little, the result says that. A passing test shows that the reported case is fixed, not that the change is right in every case, so the engineer still has to read it.

Each run gets its own Docker container without network, keys or host folders, with limits on memory, CPU, processes and time, and it is deleted afterwards. [How far that protection goes](docs/ARCHITECTURE.md#running-code-from-a-project).

## What is real and what is simulated

| Part | In the default setup |
|---|---|
| Workflow, permissions, approvals, audit, search, verification | Real |
| Bug tickets | Real. The code of the sample project [tidyshop](backend/seed/projects/tidyshop) runs in real containers, and its bugs are real mistakes in that code |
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
| [Demo walkthrough](docs/DEMO.md) | The three scenarios and the bug tickets, step by step |

## Development

```bash
docker run -d --name ops-pg -p 5432:5432 -e POSTGRES_USER=opspilot -e POSTGRES_PASSWORD=opspilot pgvector/pgvector:pg17
docker run -d --name ops-redis -p 6379:6379 redis:7-alpine

cd backend
uv venv && uv pip install -r requirements.lock --group dev && source .venv/bin/activate
alembic upgrade head
(cd ../infra/demo-lab && uvicorn demolab.main:app --port 8100) &
export SANDBOX_TOKEN=local-sandbox-token SANDBOX_URL=http://localhost:8200
(cd ../infra/sandbox-runner && uvicorn runner.main:create_app --factory --port 8200) &   # needs Docker
EMBEDDING_BACKEND=hashing uvicorn app.main:create_app --factory --port 8000 &

cd ../frontend && npm ci && npm run dev      # http://localhost:5173
```

```bash
cd infra/sandbox-runner && ../../backend/.venv/bin/pytest   # needs Docker, starts real containers
cd backend && pytest -n 4 && ruff check . && mypy app     # uses its own database, opspilot_test
cd frontend && npm test && npm run typecheck
cd frontend && npx playwright install chromium && E2E_URL=http://localhost:8080 npm run e2e
```

## What has been tested

On 29 December 2026, on one Linux machine:

| Check | Result |
|---|---|
| Backend tests with PostgreSQL, Redis and the demo lab | 165 passed |
| Sandbox runner tests with real Docker containers: network, limits, leftovers, hostile code | 31 passed |
| Interface unit tests | 24 passed |
| Browser tests with the services started directly, including all three scenarios, and two bug tickets with real containers | 12 passed |
| Local embedding model | Runs in the container. Similarity floor set with 16 queries, see [Search](docs/RAG.md) |
| Loki and Prometheus adapters against real servers | One full investigation completed, 24 December |

With Gemini 3.5 Flash-Lite, six bug tickets were worked, written as a tester would, without any code in them. Four real bugs were reproduced and got a fix that passed all tests. For one of these, the code came from this repository on GitHub. A wrong report was tested and found to be wrong, though it was first labelled "needs more detail", which is corrected and covered by a test now. A vague ticket was sent back. All of this was on the small sample project, so it does not show how well larger projects work.

With the same model, the agents ran six incident investigations on 24 December: the orders incident four times, the other two once each. All six found the cause that the scenario had set, proposed a fix that undid it and ended with a measured recovery. An earlier version once restarted the orders service without looking at its latest release. Since then the infrastructure agent is sent back when it tries to finish without having checked recent releases and settings. Three of the orders runs could also read the report of an earlier run in the knowledge base. The one in the video could not. Six runs of three known scenarios show that the system works with a real model. They do not measure how good its reasoning is on unknown incidents.

Opening a pull request is only tested against a stand-in for GitHub, because no token was available. gVisor was not tried.

Not tested, because no accounts or keys were available: NVIDIA with a real key, Jira Cloud, and a Kubernetes cluster. Their adapters are only tested against recorded message formats. Test coverage has not been measured.

## Not done

- No single sign-on. Accounts are local, with four fixed roles.
- The workflow engine runs inside the API process. Several API processes can run side by side, but there is no separate worker.
- Bug tickets work for Python projects with pytest whose dependencies come as wheels from PyPI. Projects that need a database, a browser or another service to run their tests are not supported.
- Scanned PDFs are refused, because there is no OCR.

## License

MIT, see [LICENSE](LICENSE).
