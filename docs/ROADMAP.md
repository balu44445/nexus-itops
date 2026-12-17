# Incremental delivery and portfolio evidence

## Increment 1: local recovery loop

Implemented: a synthetic incident, deterministic evidence correlation, constrained recovery plan,
approval/dry-run, verification, SQLite audit, lightweight metrics, mock ITSM and optional REST adapter,
tests, local launcher, Compose configuration, and a reproducible measurement script.

See `VALIDATION.md` for exactly which checks were run. Use its retained execution evidence for Docker and remote CI outcomes. Live ServiceNow and
production workloads remain outside validated scope.

## Increment 2: dependency recovery, measurement, and exportable evidence

Implemented: a separate local inventory API, real order-to-inventory HTTP calls, independent
dependency probes, a second fixed runbook, mixed/unknown-fault manual review, and approvals bound
to both service instances. Recovery samples must remain healthy on consistent instances.

An isolated smoke runner now starts and cleans up its own lab. The benchmark runner records healthy
baselines, repeated trials, counts and latency distributions, and retains raw data. CI runs both
scenario demos; report uploads are opt-in. Versioned traces and an offline consistency checker expose
approval-before-execution and verification-before-resolution evidence without claiming a GENESIS
integration or formal proof. See `VALIDATION.md` for observed tests and measured local results.

History APIs now have validated pagination, while metrics use SQL aggregates instead of loading
all incident/event documents. Per-incident trace export keeps the complete event sequence.

## Increment 3: durable ticket delivery

Implemented: transactional SQLite delivery intents, unique create/recovery-note jobs, a pending-job
worker, interruption recovery into review, ordered note delivery, explicit operator retry with
duplicate acknowledgement, adapter-instance binding, queue metrics, and a mock-only HTTP outage demo.
Delivery metadata cannot replace newer incident state. Verified service recovery stays resolved if
subsequent ticket delivery is interrupted or fails. See `TICKET_DELIVERY.md` and the validation record.

## Increment 4: existing-ticket reconciliation

Implemented: bounded correlation lookup, non-mutating preview, fresh expected-ID confirmation,
operator-only attachment, atomic note activation, and lookup-before-create-retry. Ambiguous,
missing, unreadable, or changed-origin records stay in review. A mock acknowledgement-loss demo
proves an existing record can be attached with one original create attempt. Mock records can
persist across controller adapter restarts. Live ServiceNow and global uniqueness remain unproven.

## Increment 5: local operations console

Implemented: a buildless same-origin console for live health, evidence, role-specific runbooks,
reviewed delivery, audit history, and full trace export. Mock-only scenario controls use fixed local
fault endpoints and block overlapping incidents or unfinished delivery. Tokens stay in tab memory.
Browser verification exercised gated recovery and existing-ticket attachment with one create attempt.
See `CONSOLE.md` and `VALIDATION.md` for the observed workflow and limits.

## Increment 6: storage upgrades and single-controller ownership

Implemented: ordered transactional SQLite schema versions, adoption of known unversioned history,
refusal of future/incompatible layouts, an incident-audit lookup index, and a local process guard
acquired before migrations and interrupted-work recovery. Cleanup releases ownership on failed
startup or exit. The isolated restart runner checks a competing start, forced process death during
verification, preserved history, no action replay, and later external recovery. See `STORAGE.md`.
This enforces the existing single-controller boundary; distributed leases remain future work.

## Increment 7: isolated container verification and CI gates

Implemented: a source-only staged build context, local Docker endpoint checks, generated project and
credentials, loopback port discovery, three verification modes, console API contract checks, restart
history comparison, redacted logs, and owned cleanup with recovery instructions. Reports distinguish
readiness, blocking, runtime success, and cleanup failure. The CI container matrix runs after Python
checks. All three scenarios subsequently passed on real Docker in public Ubuntu CI.
See `CONTAINER_CHECKS.md` and the observed validation record.

## Increment 8: automated browser workflows and portfolio evidence

Implemented: optional pinned Playwright/Chromium checks, isolated Python service fixtures, eight
recovery/delivery cases across desktop and narrow viewports, a cancellation/access/storage case,
real trace downloads and consistency checks, screenshots/videos, and a separate browser CI job.
The suite drives the actual console for injection, approval, execution, retry, and attachment.
It blocks unexpected external page requests and uses public fixture credentials in disposable labs.
A case study and recorded UI example support portfolio presentation. See `BROWSER_TESTS.md` and
`VALIDATION.md` for actual local and public CI outcomes.

## Increment 9: local staging controls

Implemented: staging defaults that disable new recovery execution and controller fault injection,
global audited pause/resume with revision checks, approver-only resume, a final pre-side-effect gate,
schema-contract protection against older binaries, worker readiness, a real-process staging smoke
runner, and a console pause/resume regression. See `PRODUCTION_READINESS.md` for current scope.
This begins the production-hardening work; hosting and a real pilot target are still undefined.

## Immediate next milestones

1. **Public verification delivered:** the repository is published at
   [balu44445/nexus-itops](https://github.com/balu44445/nexus-itops). Both Python versions and all
   three real Docker scenarios passed. The validation record retains exact browser/CI results;
   local Docker availability remains separate. Artifact uploads stay opt-in.
2. **Portfolio walkthrough:** review the retained UI recording and case study, record a narrated
   walkthrough if desired, and tailor resume statements to a supplied target JD. Local automated
   Chromium checks are implemented; cross-browser/physical-device coverage remains optional.

## Further increments

1. **Broader evaluation:** extend controlled trials, negative cases, transient network behavior, and
   repeated healthy observation windows. The current small sample does not establish general
   diagnostic accuracy. Scripted approval latency is not human decision time.
2. **Durable coordination:** distributed execution leases, idempotent action records, worker
   recovery beyond the local process guard, audit retention, and stronger external delivery consistency beyond visible-record checks.
3. **Observability:** optional Prometheus/Grafana profile and structured request logs, followed by
   trace correlation. Keep the current laptop quick start available.
4. **Policy and workflow verification:** enterprise identity and policy-as-code in a separate sandbox;
   export NEXUS event traces for GENESIS invariant checks once its interface is available.
5. **AI-assisted explanation:** optional structured diagnostic summaries evaluated against known
   evidence. Keep authorization and tool execution deterministic; LLM output must never grant access
   or bypass the allowlist. No model subscription is required by the current MVP.
6. **Infrastructure adapters:** only after the local gates are tested, consider sandbox containers or
   Kubernetes with narrow permissions. Azure/Terraform are not implemented skills in this release.

## Skills demonstrated by the current source

No target job description was supplied: the JD requirements in the chat are placeholders. This is a
project-feature map, not a claim about prior employment, years of experience, or production scale.
Tailor future resume statements to an actual JD and retained execution evidence.

| Skill area | Concrete implementation | Current boundary |
| --- | --- | --- |
| Python API engineering | FastAPI services, typed inputs, HTTP clients, lifecycle monitor | Local single-worker MVP |
| Incident operations | Repeated probes, independent dependency evidence, deduplication, verification | Two controlled fault families |
| Automation safety | Distinct role credentials, plan-bound approval, dry-run, allowlist | Demo identities, no SSO/OPA |
| Persistence and audit | Versioned transactional upgrades, process ownership guard, atomic records/jobs, interruption review | Local Linux/macOS filesystem; no distributed or tamper-proof claim |
| ServiceNow integration | Mock mode, durable ordered delivery, Table API POST/PATCH contract | Live instance untested; no exactly-once/ITOM/CMDB claim |
| Containers and delivery | Dockerfile, Compose lab, GitHub Actions workflow | Configured; report actual runtime/CI validation separately |
| Verification | Both flows, policy/state/failure tests, trace consistency checks | Local tests and recorded events; no formal-proof claim |
| Operational measurement | Repeated trials, healthy baseline, retained samples and latency summaries | Small local sample; no production MTTR or accuracy claim |

GENESIS supplies complementary workflow-verification context from the user's earlier POC. This
repository does not invent GENESIS implementation details or claim an existing integration.
