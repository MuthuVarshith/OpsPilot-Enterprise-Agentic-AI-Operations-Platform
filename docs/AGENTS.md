# Agents

An agent is a role description, a list of tools and an output type. LangGraph decides which agent runs next. Agents do not call each other and never touch the database.

| Agent | Reads | Tools | Returns |
|---|---|---|---|
| Triage | The ticket and the service catalogue | None | Severity, service, type, symptoms, missing information. Then one objective per investigator |
| Logs | Its objective | `search_logs`, `get_error_groups` | Findings |
| Infrastructure | Its objective | `check_api_health`, `query_metrics`, `get_service_status`, `get_service_dependencies`, `get_deployments`, `get_service_config`, `get_container_health` | Findings |
| Knowledge | Its objective | `search_documentation`, `find_similar_incidents`, `get_document_chunk` | Findings |
| Root cause | All evidence, earlier attempts | None | Up to three causes with evidence for and against |
| Remediation | The likely cause, allowed actions, current version, settings and replicas | None | Actions with arguments, risks, manual steps |
| Verification | Measurements before and after | The log and infrastructure tools | Its opinion. The measurements decide |

The infrastructure agent has two required tools, `get_deployments` and `get_service_config`. If the model stops without using them, it is sent back once.

The code is in `backend/app/agents`. Output types are in `contracts.py`.

## Agents for bug tickets

| Agent | Reads | Returns | What decides |
|---|---|---|---|
| Bug reproduction | The ticket, the most relevant source files, one existing test, earlier attempts | A pytest file and the sentence of the ticket it checks, or what is missing | The sandbox run. The test must fail in the project's code, or on an assertion after running it, twice in the same way |
| Code fix | The ticket, the failing test, the error, the lines it ran, the files | The cause, the faulty code and exact replacements | The sandbox run. The new test passes and no test that passed before is lost |

Neither has tools. The workflow runs the code and hands back why an attempt was turned down. Two tests that pass end the search with "not reproduced".

## From finding to fact

1. An investigator must cite the tool result (`T7`) and may quote it.
2. `ground()` looks for the quote in the saved result. Found: **fact**. No quote, or not found: **observation**. The result does not exist or failed: dropped, and an `evidence.rejected` event says so.
3. The root cause agent cites evidence (`E4`). Unknown references are removed.
4. `calibrate()` caps the confidence:

| Independent kinds of measurement in favour | Highest confidence |
|---|---|
| 0 (documents alone) | 20% |
| 1 | 50% |
| 2 | 75% |
| 3 or more | 90% |

Each kind of measurement against a cause takes off 10 points. The interface shows the reason and the model's own number when it was higher.

A fact means "the tool really returned this". It does not mean that the statement around the quote is the only way to read it.

## Untrusted text

Tickets, logs and documents can contain instructions. They are passed inside marked blocks, and every agent is told to treat them as data. That is not relied on for safety: whatever a model answers, it can only name registered tools, and sensitive ones need a person.

## Limits

| Setting | Default |
|---|---|
| `AGENT_MAX_STEPS`, tool rounds per agent | 6 |
| `MAX_INVESTIGATION_ROUNDS` | 2 |
| `MAX_REMEDIATION_ATTEMPTS` | 2 |
| `MAX_REPRODUCTION_ATTEMPTS`, `MAX_FIX_ATTEMPTS` for bug tickets | 3 |
| `NODE_TIMEOUT_SECONDS`, one step | 300 |
| `WORKFLOW_TIMEOUT_SECONDS`, working time without waiting for approval | 1800 |

## Adding a tool

Register a `ToolSpec` in `backend/app/tools/catalog.py` with an input model, a permission and a risk. Add its name to an agent's `allowed_tools`. A tool marked `sensitive` cannot be registered with automatic retries, and is offered to the remediation agent instead.
