# Running OpsPilot

## Docker Compose

```bash
cp .env.example .env      # optional, every value has a default for a local demo
docker compose up --build
```

| Service | Role | Port on your machine |
|---|---|---|
| `web` | nginx with the interface, forwards `/api` | 8080 (`WEB_PORT`) |
| `api` | FastAPI and the workflow engine | none |
| `migrate` | Creates the tables, then exits | none |
| `demo-lab` | Simulated services | none |
| `sandbox-runner` | Starts the throwaway containers for bug tickets. Has the Docker socket | none |
| `postgres`, `redis` | Data | none |
| `prometheus`, `loki` | Only with `--profile observability` | 9090, 3100 |

All ports are bound to 127.0.0.1. Data stays in the volumes `postgres` and `models`. `docker compose down -v` deletes them.

The API image is about 2.4 GB with PyTorch and 460 MB without. The first start downloads the embedding model, about 130 MB. The platform works during the download, but document search is not ready.

## Demo accounts

| Email | Role | Notes |
|---|---|---|
| `admin@opspilot.example` | Admin | Users, integrations, model check |
| `operator@opspilot.example` | Operator | Starts investigations |
| `approver@opspilot.example` | Operator | The second person |
| `tester@opspilot.example` | Tester | Reports bugs and starts their reproduction. Cannot approve |
| `viewer@opspilot.example` | Viewer | Reads only |

The password is `opspilot-demo`, or `SEED_PASSWORD`.

## Bug tickets for your own projects

1. Sign in as an administrator, open **Bug tickets** and press **Add a project**. Public repositories need nothing else.
2. For private repositories, and to get pull requests instead of patch files, put a fine-grained token in `.env` as `GITHUB_TOKEN`. Give it only the repositories you test, with **Contents** and **Pull requests** set to read and write. The API uses it. It is never passed to the sandbox runner or to a container.

The project needs pytest tests, and dependencies in `requirements.txt` or `pyproject.toml` that PyPI offers as wheels. With Gemini or NVIDIA selected, up to 60,000 characters of the most relevant source files are sent to that provider for each step, with recognised credentials removed. Free tiers may use what they receive for training, so check the terms before you use private code.

The limits per run are `SANDBOX_MEMORY_MB`, `SANDBOX_CPUS` and `SANDBOX_TIMEOUT_SECONDS`. With Podman or rootless Docker, set `DOCKER_SOCKET` to the path of the socket. To run without this feature, stop the service: `docker compose stop sandbox-runner`. Everything else keeps working.

## Beyond a local demo

OpsPilot has not been run in production. Before exposing it:

- Set `ENVIRONMENT=production`, `COOKIE_SECURE=true` and a random `JWT_SECRET`. It refuses to start without them.
- Set `DEMO_MODE=false` before the first start. Then no demo accounts, services or documents are created. `ADMIN_EMAIL` and `SEED_PASSWORD` create the first administrator.
- Set your own `POSTGRES_PASSWORD`.
- Set your own `SANDBOX_TOKEN`, and read [what the sandbox does not protect against](ARCHITECTURE.md#running-code-from-a-project). For code you do not trust, run the sandbox runner on a separate machine or set `SANDBOX_RUNTIME=runsc` with gVisor.
- Add your services with `PUT /services/{name}` ([API](API.md)), and choose live adapters on the Integrations page.
- Put a TLS proxy in front of `web` and raise `TRUSTED_PROXY_COUNT` by one per proxy, or sign-in limits count all visitors as one.
- Back up PostgreSQL. It holds the audit log and the saved state of running investigations.
- Set `OTEL_EXPORTER_OTLP_ENDPOINT` to send traces to a collector.

`/readyz` on the API reports whether the database and Redis answer. Logs are JSON lines with a correlation id that also appears in every error message.

## Common problems

| What you see | What to do |
|---|---|
| Port 8080 is in use | Set `WEB_PORT` |
| The knowledge page shows an index error | The model could not be downloaded. Check access to huggingface.co, or use `EMBEDDING_BACKEND=hashing`, then press **Rebuild the index** |
| "gemini is selected but cannot be used" | The key is missing or the model has no free tier. The text says which |
| "The sandbox is not ready" | `docker compose logs sandbox-runner`. The first start downloads the Python image |
| An investigation is paused | The reason is next to its status. Fix it, then press **Resume** |
