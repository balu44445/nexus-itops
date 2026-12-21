# NEXUS

**v0.10 staging increment:** [OIDC browser sign-in and the disposable Keycloak check](docs/SSO.md).
See [SSO validation status](docs/VALIDATION_SSO.md) before relying on this branch.

[![tests](https://github.com/balu44445/nexus-itops/actions/workflows/tests.yml/badge.svg)](https://github.com/balu44445/nexus-itops/actions/workflows/tests.yml)

[Public repository](https://github.com/balu44445/nexus-itops) · [CI runs](https://github.com/balu44445/nexus-itops/actions)

**Autonomous Enterprise IT Operations & Self-Healing Platform — local MVP**

NEXUS detects an outage, gathers evidence, proposes a constrained recovery action, requires a
separate approval, executes the action, verifies health, and records the outcome. The completed version 0.8 MVP
is an operations laboratory you can run on a laptop without cloud accounts, paid APIs, or production
access. It complements GENESIS workflow verification by demonstrating operational incident recovery.

**Version 0.9 adds local staging controls:** deployment-disabled execution and fault injection,
a durable pause/resume control, stale-command protection, and worker readiness. This begins the
production-hardening phase; real target adapters and deployment remain future
work. Start with the [staging guide and production roadmap](docs/PRODUCTION_READINESS.md).

**Two working scenarios:** synthetic order-service memory pressure and a controlled inventory
dependency outage. The order API really calls a separate inventory API over local HTTP. NEXUS
correlates order failures with direct dependency probes, typed telemetry, boot/fault IDs, and logs,
then chooses the matching approved runbook. Overlapping faults and arbitrary unreachable dependencies
stay in manual review. Recovery requires three healthy samples from consistent service instances.

The memory gauge is simulated. This does not exhaust host memory, diagnose a real memory leak,
restart Docker, or claim production-scale autonomy. Detection and diagnosis run automatically;
execution remains approval-gated. No LLM is required. Exportable event traces and an offline workflow
checker complement GENESIS; no integration with the user's earlier GENESIS code is claimed.

![NEXUS console showing a controlled local incident](docs/assets/console.png)

Screen from the isolated mock-ITSM lab. [Recorded browser run](docs/assets/browser-demo.webm) ·
[Project case study](docs/CASE_STUDY.md) · [Observed validation](docs/VALIDATION.md)

## Quick start: Python

Requires Python 3.11+ on Linux or macOS and three free loopback ports: 8000, 8001, and 8002.
Clone the repository and start the local lab:

```sh
git clone https://github.com/balu44445/nexus-itops.git
cd nexus-itops
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-dev.txt
python scripts/init_env.py
python scripts/local.py
```

Leave that terminal running. In a second terminal, from the repository:

```sh
source .venv/bin/activate
python scripts/demo.py
python scripts/demo.py --scenario dependency-outage
```

The demo deliberately exercises the policy gates and writes a timestamped evidence report to
`reports/demo-<incident-id>.json`. Reports contain measured durations, the incident, recovery samples,
and ordered audit events, without credentials. Timings describe a single synthetic local run, not an
SLA, production MTTR, or statistically meaningful benchmark. Reports and runtime data are ignored by Git.

- [Local operations console](http://127.0.0.1:8000/console)
- [NEXUS API explorer](http://127.0.0.1:8000/docs)
- [Controller metrics](http://127.0.0.1:8000/metrics)
- [Demo orders](http://127.0.0.1:8001/orders)
- [Demo metrics](http://127.0.0.1:8001/metrics)
- [Inventory stock](http://127.0.0.1:8002/stock)
- [Inventory metrics](http://127.0.0.1:8002/metrics)

`init_env.py` generates three separate random credentials in `.env` with restrictive file permissions.
Existing values in your shell override the file. Use `X-Nexus-Token` with the operator or approver
credential in the API explorer, and `X-Demo-Token` for demo control endpoints. Never commit `.env`.
The launcher uses one worker per service. A local file guard prevents two controllers from owning
the same canonical database path; do not add `--workers` or hot reload. Database upgrades run
transactionally before interruption recovery. See [storage and restart safety](docs/STORAGE.md)
before upgrading an existing lab.
It waits for inventory readiness before starting orders, then starts the controller. Optional
`NEXUS_PORT`, `DEMO_PORT`, and `INVENTORY_PORT` settings select distinct loopback ports for Python mode;
Compose uses published defaults 8000/8001/8002. Optional `NEXUS_BIND_PORT`, `DEMO_BIND_PORT`,
and `INVENTORY_BIND_PORT` settings change its host ports; Python demo clients use the separate
`NEXUS_PORT`, `DEMO_PORT`, and `INVENTORY_PORT` settings. An older generated `.env` continues to work: the inventory
URL defaults to loopback port 8002. Existing history remains readable.

## Operations console

Open `http://127.0.0.1:8000/console` after starting the local services. The console is served by
FastAPI and needs no JavaScript build step, CDN, cloud account, or separate web server.

1. Connect with `NEXUS_OPERATOR_TOKEN` from your generated `.env` and inject **Memory pressure**.
2. Wait for detection, inspect **Evidence**, and open **Runbook**. **Preview recovery** leaves the
   fault active; execution stays disabled until the exact plan is approved.
3. Disconnect and connect with `NEXUS_APPROVER_TOKEN`. Review the plan and confirm its approval.
4. Reconnect as operator, preview the current plan, then confirm **Execute approved recovery**.
5. Inspect the three recovery samples, ticket delivery, and audit history. Export the full JSON trace.

The scenario menu also supports inventory outage, one failed mock ticket create, and a lost mock
create acknowledgement. The latter exposes **Delivery → Look for existing ticket → Attach existing
ticket**, with a fresh server lookup before attachment. See the [console walkthrough](docs/CONSOLE.md).

Tokens live only in this tab's JavaScript memory; disconnect and page reload clear access. They are
never embedded in assets, URLs, cookies, or browser storage. Keep your generated tokens private.
The public page shell contains no operational records. All data and actions require an authenticated
role; the server enforces permissions independently of the controls shown in the browser. Demo
injection requires operator access, mock ITSM, healthy services, no active incident, and no unfinished
delivery jobs. This is a local lab with static role credentials, not enterprise SSO.

## Isolated smoke test and repeatable measurements

This command starts its own three-service lab with temporary credentials, a temporary database, and
available loopback ports, runs both scenarios, and shuts down the owned processes. It leaves your
ordinary `.env` and database unchanged. No Docker or existing running services are needed:

```sh
python scripts/smoke.py
# Also measure a healthy baseline and three extra trials per scenario:
python scripts/smoke.py --benchmark-trials 3
# Prove service recovery survives a deliberately failed mock ticket delivery:
python scripts/smoke.py --ticket-failure
# Find and attach an existing mock ticket after its create acknowledgement was lost:
python scripts/smoke.py --ticket-reconciliation
# Prove a competing start is blocked and a crash during verification is not replayed:
python scripts/restart_smoke.py
```

Reports and service logs are saved under `reports/smoke-<run-id>/`. To benchmark an already running
lab, use `python scripts/benchmark.py --trials 3`. Every summary retains the raw trials, sample counts,
min/median/mean/max and nearest-rank p95, runbook selections, and policy checks. Approval request time
is measured separately from execution/verification; scripted approval contains no human decision delay.
A six-second healthy baseline reports its probe count and any new incidents. Small local trial sets
do not establish production diagnostic accuracy, an MTTR improvement, or an SLA.

The ticket-outage demo injects one mock-only delivery failure, proves it is not automatically
replayed, recovers the service while its recovery note waits, then exercises an operator-reviewed
retry and ordered note delivery. It makes no ServiceNow network calls. Durable jobs survive restart;
uncertain or interrupted attempts require review. See [delivery states and retry contract](docs/TICKET_DELIVERY.md).

The reconciliation demo saves a mock ticket but deliberately loses its create acknowledgement.
NEXUS previews the existing correlation match, requires the operator to confirm its ID against a
fresh lookup, and attaches it without another create attempt. Missing, multiple, incomplete, or
unreadable results stay in review. See [reconciliation contract](docs/RECONCILIATION.md).

The restart runner owns a separate temporary lab. It blocks a competing controller, kills only its
own controller after a recovery action but before verification, then restarts it on the same database.
The execution becomes interrupted/failed; no action is replayed and later healthy samples establish
external recovery. It checks the demo service counter shows one restore, then saves the audit and
trace evidence under `reports/restart-<run-id>/`. This is a local process-crash check, not distributed
failover or an exactly-once guarantee.

## Quick start: Docker Compose

Requires a running Docker Engine with Compose v2 or newer. The same Python demo client can drive the containers.

```sh
python3 scripts/init_env.py
docker compose up --build -d --wait
# In a Python environment with requirements.txt installed:
python scripts/demo.py
python scripts/demo.py --scenario dependency-outage
docker compose logs nexus demo inventory
docker compose down
```

Compose binds published ports to `127.0.0.1`, uses a project bridge network, drops container capabilities,
runs as a non-root user, and persists SQLite in a named volume. It does not mount the Docker socket
or host directories. The bridge permits outbound connections; it is not an egress firewall.
Compose is mock-only for ITSM. The demo process readiness check intentionally
stays healthy during injected application failures so the incident can be observed.

`docker compose down` keeps the audit volume. **Only to discard this local laboratory history**, use
`docker compose down --volumes`. For Python mode, stop the launcher with Ctrl+C; history remains in
`data/nexus.db`. Keep data if you need the audit. Stop services before manually resetting any data.

## Automated browser regression

The optional browser suite runs ten real Chromium cases against disposable local Python labs:
all four scenarios on desktop/narrow viewports, plus cancelled dialogs, cleared access, empty browser storage, and pause/resume controls. Actions use the actual UI, including separate approval, execution, delivery review,
and event-trace download. It requires no Docker or cloud account.

```sh
python -m pip install -r requirements-browser.txt
python -m playwright install chromium
python scripts/browser_smoke.py --preflight-only
python scripts/browser_smoke.py
```

Reports include JUnit results, screenshots, recordings, downloaded application traces, and page-error
metadata under `reports/browser-<run-id>/`. Test credentials are public fixture values restricted to
the temporary lab; the ordinary `.env` and Chrome profile are excluded. The original backend test
installation remains available without the browser dependency. See [browser coverage and artifact
contract](docs/BROWSER_TESTS.md) and the [project case study](docs/CASE_STUDY.md).

## Isolated container verification

When a local Docker engine with Compose v2 or newer is available:

```sh
python scripts/compose_smoke.py --preflight-only
python scripts/compose_smoke.py
python scripts/compose_smoke.py --scenario ticket-failure
python scripts/compose_smoke.py --scenario reconciliation
```

The full runner builds a source-only snapshot, starts a fresh project with generated credentials and
loopback ports, exercises recovery, checks the console API, verifies persisted history after controller
restart, and removes its owned containers/network/volume. Reports distinguish `passed`, `ready`,
`blocked`, and `failed`; a cleanup failure cannot produce an overall pass. It does not load the normal
`.env` or alter its lab data. See [container checks and exit codes](docs/CONTAINER_CHECKS.md).

The [public CI container matrix](https://github.com/balu44445/nexus-itops/actions/runs/50153467322) passed normal recovery, ticket failure, and reconciliation
on separate Docker labs, including restart persistence and cleanup. The current laptop still reports
`blocked / DockerCLIUnavailable`; the real container results come from Ubuntu CI. See
[validation](docs/VALIDATION.md) for the tested commit and scope.

## End-to-end flow

1. The background monitor samples order-service health/orders/telemetry and inventory health/stock/telemetry every
   two seconds. Two consecutive failures open one incident for `demo-orders`.
2. Consistent matching evidence creates a plan bound to the fault ID and both services' boot IDs.
   Unknown or overlapping failures receive `manual_review` with no executable plan.
3. Mock ServiceNow creates a durable mock ticket reference attached to the incident.
4. The operator previews the plan. `dry_run` defaults to `true`; preview performs no recovery action.
5. A distinct approver credential approves that exact plan. Approval lasts five minutes.
6. The operator explicitly requests `dry_run: false`. NEXUS rechecks fresh evidence, consumes the
   approval, records execution intent and policy, and invokes only the plan's allowlisted action.
7. Three healthy samples verify recovery. The audit records verification and an ITSM recovery note.
   Failed actions or verification remain failed; duplicate execution cannot repeat a resolved action.
   A restart during execution cannot be attributed to approved recovery; later stable recovery is
   recorded separately as `external_recovery`.

The demo script performs both local roles so the scenario is reproducible. These credentials model
role separation; this is not enterprise identity management or proof of two independent humans.

## API map

| Endpoint | Credential | Purpose |
| --- | --- | --- |
| `GET /health` | None | Controller liveness, not target service health |
| `GET /ready` | None | Database readability and fresh, running controller workers |
| `GET/POST /api/controls/execution` | Role token | Inspect/pause execution; approver-only resume with current revision |
| `GET /metrics` | None | Aggregate Prometheus text counters, no incident details |
| `GET /api/session` | Operator or approver | Current role, adapter, and policy |
| `GET /api/overview` | Operator or approver | Read-only live health and counts |
| `POST /api/demo/incidents` | Operator | Fixed mock-only incident scenario |
| `GET /api/incidents` | Operator or approver | Incident history |
| `GET /api/incidents/{id}` | Operator or approver | Evidence, plan, approval, verification |
| `GET /api/incidents/{id}/trace` | Operator or approver | Versioned incident/event export |
| `GET /api/incidents/{id}/verification` | Operator or approver | Audit workflow consistency checks |
| `GET /api/incidents/{id}/tickets` | Operator or approver | Durable delivery status, attempts, and errors |
| `GET /api/audit?incident_id={id}` | Operator or approver | Ordered audit events |
| `POST /api/scan` | Operator | Manual additional observation |
| `POST /api/incidents/{id}/approve` | Approver | Body: `{"plan_id":"..."}` |
| `POST /api/incidents/{id}/remediate` | Operator | Body below |
| `POST /api/incidents/{id}/tickets/retry` | Operator | Reviewed retry of a job awaiting review |
| `POST /api/incidents/{id}/tickets/reconcile` | Operator | Preview/attach a fresh single visible correlation match |
| `POST /api/tickets/flush` | Operator | Dispatch up to two eligible pending jobs; never replay review jobs |

Incident history accepts `limit` (default 100, maximum 500) and `offset` (default 0), newest first.
Audit reads accept the same parameters with a default limit of 200 and increasing event sequence.
Both return JSON arrays; advance the offset until the page is empty. A full per-incident trace is
exported separately so pagination does not remove verification evidence. Metrics use database
aggregates rather than deserializing the history.

```json
{"plan_id": "<current plan id>", "action": "restore_demo_memory", "dry_run": true}
```

Use `dry_run: false` only after approval. HTTP 401 means invalid credential, 403 means wrong role,
409 means policy or current-state conflict, and 422 means invalid input. Execution returns HTTP 200
with an incident outcome; clients must inspect `incident.status` to distinguish `resolved` from
`failed`. Demo controls: `POST :8001/faults/memory-pressure`, `GET :8001/telemetry`, and the private
runbook target `POST :8001/admin/restore-memory`, all requiring the demo credential.
Inventory controls use the same local demo credential on port 8002:
`POST /faults/dependency-outage`, `GET /telemetry`, and `POST /admin/restore-availability`.
The two allowed actions are `restore_demo_memory` on `demo-orders` and
`restore_inventory_availability` on `demo-inventory`; they cannot be substituted for each other.

## Export and check workflow evidence

The trace endpoint returns `nexus.trace.v2` for current approval flows (historical v1 remains
readable), with the incident and ordered events. To check a current
demo report offline:

```sh
python scripts/verify_trace.py reports/demo-<incident-id>.json
```

The checker detects missing/reused/expired approvals, action or role mismatches, missing recovery
evidence, insufficient or unhealthy samples, and inconsistent service instances. `valid: true`
means the recorded workflow is consistent, including an incident still awaiting approval; inspect
`incident_status` to determine whether it recovered. This is application evidence checking, not
cryptographic integrity or a formal proof. See [trace contract](docs/TRACES.md).

## Tests and quality checks

```sh
python -m pytest -q
python -m ruff check .
python -m ruff format --check .
```

The test suite drives the actual FastAPI handlers through an in-process HTTP transport and includes
incident correlation, unknown failures, role restrictions, approval expiry, stale faults, boot changes,
concurrent execution, interrupted execution, SQLite persistence, failed verification, and an isolated
ServiceNow HTTP contract test. `scripts/demo.py` separately exercises real sockets and the automatic
background detector. CI also runs `scripts/smoke.py`. Report uploads are opt-in with the repository variable
`NEXUS_UPLOAD_ARTIFACTS=true` and one-day retention; local reports and CI logs remain available. GitHub Actions is
tested on Python 3.11 and 3.13. See [validation](docs/VALIDATION.md) for actual local and remote results,
the tested source commit, and repeatable commands.

## Optional ServiceNow sandbox adapter

Mock mode is the default and makes **no ServiceNow network calls**. The optional Table API adapter
supports incident creation and recovery work notes; it does not claim licensed ITOM/CMDB integration
or set ServiceNow incident resolution fields. See [adapter setup](docs/SERVICENOW.md). Real adapter
calls require explicit sandbox configuration and are not needed for the MVP demo.
Ticket creation and recovery-note intents are stored in the same SQLite transactions as their
incident events. The first attempt runs inline; a single background worker resumes never-started
pending work. Failed or interrupted deliveries are not automatically repeated. Retrying a review job
requires `{"operation":"create","acknowledge_possible_duplicate":true}` (or `recovery_note`) after
checking whether the earlier request already succeeded. Delivered jobs cannot be retried, and jobs
are bound to the original adapter instance. Exactly-once external delivery is not claimed.
Create retries now perform a bounded correlation lookup first; any visible or conflicting ticket
evidence blocks another create. Prefer reconciliation after an uncertain response. A missing visible
match is not global proof of absence because external permissions and consistency can limit reads.

## Repository guide and scope

- [`nexus/`](nexus/): controller API, deterministic engine, SQLite audit, demo client, ITSM adapters.
- [`demo_service/`](demo_service/): order API, inventory dependency, and constrained fault controls.
- [`scripts/`](scripts/): credential generation, local launcher, incident and ticket-outage demos, benchmarks, trace checker.
- [`tests/`](tests/): isolated tests; no external infrastructure required.
- [Architecture and state model](docs/ARCHITECTURE.md)
- [Safety boundaries and limitations](docs/SAFETY.md)
- [Next increments and skills demonstrated](docs/ROADMAP.md)

This release has two demo services, two fault families, two runbooks, a single controller worker, and lightweight
metrics. It does not yet include Kubernetes, Terraform, Azure, Grafana, distributed workers, OPA,
enterprise SSO, or an LLM agent. Those are future increments with distinct validation needs.

References used for implementation: [FastAPI testing](https://fastapi.tiangolo.com/tutorial/testing/),
[Docker Compose readiness ordering](https://docs.docker.com/compose/how-tos/startup-order/), and
[ServiceNow Table API](https://www.servicenow.com/docs/r/api-reference/rest-apis/c_TableAPI.html).
