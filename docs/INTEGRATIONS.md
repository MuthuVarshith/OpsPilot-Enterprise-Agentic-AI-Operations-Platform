# Integrations

Each capability has a simulated adapter and one or more live ones. Set the variables in `.env`, restart, then choose the adapter on the **Integrations** page as admin and press **Test connection**. Every tool result records which adapter it came from.

| Capability | Live adapter | Settings | Tested against |
|---|---|---|---|
| Logs | Grafana Loki | `LOKI_URL` | A real Loki 3.5.7, fed by the demo lab |
| Metrics | Prometheus | `PROMETHEUS_URL`, optional `PROMETHEUS_QUERIES` | A real Prometheus 3.7.3, scraping the demo lab |
| Ticketing | Jira Cloud | `JIRA_BASE_URL`, `JIRA_EMAIL`, `JIRA_API_TOKEN`, `JIRA_PROJECT_KEY` | Recorded message formats only |
| Infrastructure | Kubernetes | `KUBERNETES_API_URL`, `KUBERNETES_TOKEN`, `KUBERNETES_NAMESPACE`, `KUBERNETES_CA_FILE` | Recorded message formats only |
| Health checks | HTTP | An address per service in the service catalogue | Recorded message formats only |

## Loki and Prometheus with the demo lab

```
LOKI_URL=http://loki:3100
PROMETHEUS_URL=http://prometheus:9090
LOKI_PUSH_URL=http://loki:3100
```

```bash
docker compose --profile observability up --build
```

Then switch **Logs** and **Metrics** on the Integrations page. The connection is live, the services behind it are still the simulated ones. Prometheus only knows what it has scraped, so wait a few minutes for history.

## Your own systems

- **Loki** streams need the labels `service` and `level`. Lines can be JSON or plain text.
- **Prometheus** metric names differ everywhere. `PROMETHEUS_QUERIES` is a JSON object from OpsPilot's metric name to PromQL, where `$service` is replaced by a quoted literal: `{"cpu_percent": "100 * avg(rate(container_cpu_usage_seconds_total{pod=~$service}[5m]))"}`.
- **Kubernetes** maps a service to the Deployment of the same name. Use a service account limited to one namespace, with `get` and `list` on deployments, replicasets and pods, and `patch` on deployments only if fixes may be applied.
- **Jira** receives comments and status changes for incidents that carry an external reference. An API token from a free Jira Cloud site is enough.
- **HTTP health** only calls the addresses in the service catalogue. Neither a ticket nor a model can supply one.

Agents only see services that are in the catalogue. An admin adds them with `PUT /services/{name}`. There is no page for it yet.
