# Architecture

In v0.10 staging OIDC mode, Authlib exchanges the authorization code with PKCE and verifies the
provider ID token. NEXUS maps one signed application role to a stable issuer/subject actor and
stores a short-lived session in SQLite. An opaque HttpOnly cookie plus a same-origin CSRF nonce
authenticates browser mutations. The policy gate receives the verified actor/role, and approvals
carry the identity-policy binding. Local mode retains its separate fixture credentials. See
[the SSO architecture and operational limits](SSO.md); provider tokens never become application
sessions, browser storage, or audit records.

```mermaid
flowchart LR
    C[Local browser console] -->|authenticated API| G
    C -->|read evidence and jobs| S
    C -->|mock-only allowlisted scenario| F
    F[Local fault injector] -->|token: inject flag| D[Demo order API]
    F -->|token: inject availability fault| I[Inventory API]
    D -->|real stock requests| I
    D -->|health + order probe + telemetry| M[Periodic monitor]
    I -->|health + stock probe + telemetry| M
    M --> E[Deterministic evidence rule]
    E --> P[Fault-bound recovery plan]
    A[Approver credential] -->|approve exact plan| G[Policy gate]
    O[Operator credential] -->|dry-run or execute| G
    P --> G
    G -->|allowlisted restore endpoint| D
    G -->|allowlisted availability endpoint| I
    D --> V[Repeated health verification]
    V --> S[(SQLite incidents + audit)]
    E --> S
    G --> S
    S --> J[Durable delivery jobs]
    J --> T[Mock ITSM / optional sandbox REST]
    S --> X[Versioned trace export + workflow checker]
```

## First fault and evidence

The demo service has an in-memory injected fault ID and a random boot ID. The fault sets simulated
memory utilization to 96% and makes both `/health` and `/orders` fail with HTTP 503. `/telemetry`
stays available with an authenticated typed payload. The diagnostic rule requires all of these:

- At least two consecutive unhealthy observations.
- Every observation in that detection window has HTTP 503 on both probes.
- Typed telemetry identifies `demo-orders`, `memory_pressure`, utilization >=90%, a nonempty fault ID,
  and the allocation-guard log marker.
- Those observations have the same fault ID and service boot ID.
- Inventory is independently healthy, with a consistent dependency boot ID.

This is evidence of the **known synthetic fault**, not general causal inference about real memory.
Any missing or contradictory evidence opens a manual-review incident without a plan. A later matching
window can replace that incident's plan, revoking any previous approval. Repeated observations are
deduplicated into one active incident; a partial unique SQLite index backs the invariant.

The rule uses consecutive samples, not an elapsed-time window. Manual scans count as samples.
With the default two-second periodic interval, detection latency depends on polling phase and request
latency. There is no promised detection SLA. A healthy sample resets the failure window.

## Dependency-outage evidence

`demo_service.inventory` is a separate FastAPI process. The order API makes HTTP calls to its
`/health` and `/stock` endpoints. An injected availability fault returns HTTP 503 from both inventory
endpoints while authenticated inventory telemetry remains available. Orders return an explicit
`inventory_unavailable` error and name the inventory dependency.

The controller independently probes both services. It selects the inventory runbook only when order
health and orders both fail, order-service telemetry shows normal memory and no local fault, the
order error names inventory, and repeated inventory evidence includes the availability fault ID,
guard log, and failing health/stock probes. Both service boot IDs and the target fault ID must agree
across the detection window. The plan is bound to those identities and a fixed action/target pair.

Overlapping memory and inventory faults, missing/malformed telemetry, an arbitrary transport outage,
or changing fault identities do not match either runbook. They receive manual review. An unreachable
inventory process is intentionally not treated as the injected availability fault: NEXUS cannot
prove that resetting a flag would fix an unknown connectivity or process problem.

## State transitions

```mermaid
stateDiagram-v2
    [*] --> awaiting_approval: known injected fault
    [*] --> manual_review: unknown failure
    manual_review --> awaiting_approval: new matching evidence / new plan
    awaiting_approval --> approved: distinct approver / fresh evidence
    approved --> remediating: operator / valid approval / fresh evidence
    remediating --> resolved: all verification samples healthy
    remediating --> failed: action or verification failure
    failed --> approved: new explicit approval / fresh matching evidence
    approved --> awaiting_approval: fault or boot changes / replace plan
    awaiting_approval --> manual_review: evidence no longer matches
    approved --> manual_review: evidence no longer matches
    awaiting_approval --> resolved: repeated externally restored health
    approved --> resolved: repeated externally restored health
    manual_review --> resolved: repeated externally restored health
    failed --> resolved: repeated externally restored health
```

Dry-run records an event without changing state or consuming approval. A changed fault or boot ID
invalidates a prior plan during preflight even before the next periodic scan. Re-approval of the same
still-current plan renews the five-minute approval period. A failed action consumes approval, preventing
silent retries. A process restart marks a persisted `remediating` incident failed and records the
interruption. Subsequent scans may observe external recovery but do not replay the action.

## Execution and verification

Each of the two allowed actions maps to a hardcoded HTTP endpoint. Requests cannot provide shell commands, paths,
arbitrary hosts, or alternate endpoints. Fresh evidence is checked during both approval and execution.
The demo service atomically compares boot and fault IDs before clearing the flag. An async controller
lock serializes scan, approval, and execution in one worker. The policy requires distinct authenticated
principals and an unexpired approval bound to the plan ID.

Execution intent and consumed approval commit before the side effect. Health verification checks
three samples, 0.2 seconds apart, requiring order and inventory health/business probes HTTP 200,
valid telemetry, no active faults, memory <90%, and consistent boot IDs. Approved recovery requires
the exact instances bound to the plan. A successful action response alone is not enough. Ambiguous transport errors
remain failed and require operator review; normal scans can recognize an externally healthy service.

## Persistence, observability, and adapters

SQLite stores JSON incident documents and structured, sequential audit events in WAL mode. Every
incident state update and its event use one transaction. Read APIs expose evidence and plans without
credentials. Controller metrics are derived from persisted records except the process-local monitor
error counter. Demo metrics expose a synthetic gauge and a real count of demo restore calls.
History API reads are paginated with validated bounds. SQL aggregate queries calculate metrics
without deserializing all incident documents or event details. Full trace exports remain scoped to
one incident and include all its events rather than a partial audit page.

No Prometheus server is required: all three processes expose lightweight Prometheus text metrics. The
controller samples demo JSON telemetry directly. No distributed tracing pipeline or Grafana dashboard
is installed in this increment.

The mock ITSM adapter produces a reference stored with the incident and audits recovery notes. The
optional REST adapter creates a sandbox incident using `correlation_id` and later adds verification
work notes. Incident detection and verified recovery store their delivery intents in the same SQLite
transactions as the service events. A first delivery is attempted inline; a separate single worker
dispatches at most two eligible never-started jobs per pass. Waiting recovery notes become eligible
only after creation is confirmed. Completed delivery metadata is stored separately from incident
state so a late response cannot overwrite newer evidence or recovery status.

Failed or interrupted attempts require review. A restart does not replay an in-flight request because
its external result may be unknown. Jobs and recovery-note targets are bound to their adapter mode
and original instance. Reviewed retries require an operator acknowledgement that the earlier request
may already have succeeded. No automatic external reconciliation or exactly-once delivery is claimed.
See `TICKET_DELIVERY.md` for states, limits, and the reproducible mock outage demonstration.

An operator can reconcile an uncertain create using a bounded, read-only correlation lookup on
the original adapter. Preview does not mutate delivery state; attachment requires an expected ID
that still matches a fresh single visible result. Missing, conflicting, or unreadable results stay
in review. Attaching the reference and unblocking the waiting note use one local transaction and
do not dispatch another create. Create retries also check for existing evidence before replay.
The mock record ledger persists separately from delivery intents. See `RECONCILIATION.md` for
visibility/race limits; this is not an exactly-once distributed transaction.

## GENESIS relationship

GENESIS is the user's prior workflow-verification POC. NEXUS addresses operational diagnosis,
authorization, execution, and recovery evidence. No GENESIS code is available in this repository and
no integration is claimed. NEXUS exports versioned traces and includes its own offline workflow
consistency checker for prior valid approval and verified resolution. The schema can be adapted to
GENESIS once its actual interface is supplied. The current checker does not run GENESIS, perform
formal model checking, or provide tamper-proof evidence. See `TRACES.md` for the contract.

## Local operations console

`/console` serves repository-owned HTML, CSS, and JavaScript through FastAPI. There are no remote
assets or frontend build dependencies. `/api/session` identifies the authenticated role and adapter;
`/api/overview` collects read-only health probes plus SQL aggregates without advancing the detector.
The five-second UI refresh does not add detection samples. The background monitor remains authoritative.

The operator-only `/api/demo/incidents` accepts four named scenarios. It uses the existing controller
and delivery locks, checks mock mode, healthy services, no active incident, and no unfinished jobs,
then invokes a fixed local fault endpoint. Failure flags apply only to the mock adapter. An unconfirmed
fault response restores previous mock flags, records only the error class, and requires fresh review.

The client keeps its token in module memory and omits cookies; disconnect/reload clears credentials
and records. Async reads use an epoch guard so stale responses cannot repopulate a disconnected view.
Mutations and confirmations pause refresh. Public static assets contain no credentials. API and
console responses disable caching; console pages restrict scripts/styles/connects to the same origin,
disable framing and form navigation, and render server strings as text nodes. Role checks and fresh
plan/origin checks remain server-side; button visibility is only presentation. Keep the single-worker,
loopback-only lab boundary. Browser extensions and a compromised host are outside this credential model.

## Startup ownership and schema upgrades

The application acquires `ControllerLock` before opening its Store or constructing Engine. A
nonblocking kernel file lock covers the canonical database path through startup, migration,
interrupted-work handling, monitoring, requests, and shutdown. A second controller fails startup
before touching state. The sibling `.controller.lock` file stays in place; its existence is not
ownership. The kernel releases ownership when the descriptor closes or its process dies. Linux and
macOS local filesystems are supported. Independent `:memory:` stores do not share a guard.

SQLite `user_version` records ordered schema steps. Version 1 adopts the known unversioned schema,
including adding an empty job table for early history. It does not invent historical delivery work.
Version 2 adds `(incident_id, seq)` indexing for per-incident audit reads. DDL and version updates
share one explicit transaction; failure rolls back every pending step. Column names, declared types,
primary-key markers, required non-null fields, and known table layouts are checked before adoption.
Future versions and incompatible layouts stop startup. WAL is enabled only after successful upgrade.

The guard is local, advisory cooperation between NEXUS application processes. It is not a distributed
lease, action idempotency key, defense against other SQLite clients, or support for network filesystems,
hard-linked database aliases, or deleting/replacing live guard files. Engine still uses in-process
async locks. Its existing restart handling marks an interrupted execution failed and uncertain ticket
writes in review; it never replays a consumed action. Fresh stable health can later resolve an
incident as external recovery, distinct from a verified approved execution.

Application resources use nested cleanup contexts, including on failed initialization: workers stop
before HTTP clients, adapter, Store, and ownership are released. `/health` reports schema version and
`exclusive-local` or `isolated-memory`; this is startup metadata, not target-service health.

## Isolated release verification

`scripts/compose_smoke.py` stages runtime source into a temporary build context without the normal
`.env` or data, generates a project/credentials, and pins Docker operations to a validated local Unix
socket. Compose receives explicit file/project/environment arguments and dynamic loopback ports.
The runner builds through the default builder, waits for readiness, reuses the existing HTTP demo
clients, checks console/session contracts, compares full incident traces/jobs across controller
restart, then tears down only its owned project and volume. It never accepts a project name to delete.

A preflight-only result can be `ready`; it cannot be a runtime pass. Missing prerequisites are
`blocked` and exit 2. Failures exit 1, including failed cleanup after successful runtime checks.
Reports/logs persist outside the disposable context, with generated credentials redacted. A minimal
credential-free cleanup configuration and a pinned local-socket argument list support recovery if
teardown fails. Container unit tests replace Docker commands while exercising real API records;
actual image/port/volume/restart checks ran separately on a real engine in public CI.
See `CONTAINER_CHECKS.md` and the observed `VALIDATION.md` record.

## Browser regression layer

The optional browser suite runs outside the default backend test discovery path. Each case launches
three actual Python services with temporary SQLite state, independent loopback ports, a shorter fixture
poll interval, and public test credentials passed through env. It never reads the ordinary `.env`.
A fresh Chromium context restricts page requests to that case's origin and keeps its sandbox enabled.
UI locators perform injection, role switching, preview/approval/execution, reviewed delivery, and trace
download. Read-only HTTP observations independently check final health and job attempt counts.

Screenshots and videos record visible UI. Full browser network traces/HARs are not captured; NEXUS
application traces are downloaded and checked separately. The wrapper requires ten executed cases
with zero failures, errors, or skips. Missing browser prerequisites are blocked, and preflight-only
readiness is distinct from a runtime pass. The wrapper bounds its owned pytest process group; fixture
cleanup stops services and closes contexts/videos. Browser CI is configured separately from Docker,
so container unavailability does not prevent local UI verification. See `BROWSER_TESTS.md`.

## Local staging execution controls (v0.9)

The deployment profile sets immutable execution and controller-injection capabilities. Staging
defaults both to false. Effective execution also requires the latest global audit control to be
unpaused. The engine checks this after fresh evidence and immediately before committing intent,
without an intervening await. Pause changes do not acquire the remediation lock, so they can take
effect during an awaited preflight. Already-started actions retain verification/cleanup semantics.

Global control revisions and audit append share a database transaction. Operators and approvers
can pause; resuming requires approver access, deployment capability, and the current revision.
Unknown stored control formats block execution. Schema 3 prevents older controllers that lack the
gate from opening the database. This remains local single-controller coordination. See
[staging controls and readiness](PRODUCTION_READINESS.md) for operational semantics and remaining scope.
