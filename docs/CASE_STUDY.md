# NEXUS project case study

NEXUS is a local operations laboratory that detects controlled service incidents, gathers evidence,
requires approval for a constrained recovery, verifies health, and retains an audit trail. It runs
on a laptop with Python and mock ITSM. The repository includes a Compose configuration and optional
sandbox ServiceNow REST adapter; validation of those surfaces is reported separately.

## Problem and design

Recovery automation needs evidence that the observed failure matches its proposed action. It also
needs a reliable distinction between an action request, a verified recovery, and an uncertain ticket
write. A timeout can leave an external record created even when its caller saw no acknowledgement.
Restarting a controller can similarly leave an action applied without completed health verification.

NEXUS makes those states explicit. Orders really call a separate local inventory API. Independent
probes, typed telemetry, guard logs, boot IDs, and fault IDs must agree across repeated observations
before a fixed runbook is selected. Unknown or overlapping failures stay in manual review.

The operator previews a plan; a separate approver authorizes that exact plan; the operator explicitly
executes it. Approval expires and is consumed before the allowlisted side effect. Fresh evidence is
rechecked, and three healthy samples from consistent service instances are required for resolution.

SQLite commits incident changes, audit events, and delivery intents together. A local process guard
prevents competing controller startup from interrupting active work, and versioned migrations preserve
known history. An interrupted execution is failed; later healthy observations can establish external
recovery without claiming the interrupted request completed its verification.

Ticket creation and recovery notes use separate durable jobs. Uncertain writes require review.
Correlation lookup can attach one freshly confirmed visible ticket without another create attempt.
Missing or ambiguous evidence remains in review; a reviewed retry acknowledges duplicate risk.

## Demonstrate it in two to three minutes

1. Show the healthy console and explain that this is an isolated local simulation.
2. Inject memory pressure. Inspect the failing orders probes, healthy dependency, and matching
   synthetic fault evidence. Preview the runbook and show that execution remains disabled.
3. Switch to approver access, approve the exact plan, then reconnect as operator to preview and
   execute it. Show verified health samples, delivered ticket jobs, and the ordered audit.
4. Explain the acknowledgement-loss scenario: a ticket already exists, so preview/confirm its
   correlation match and attach it. Show one create attempt and the subsequent recovery note.
5. Export the event trace and describe how its workflow checker complements the earlier GENESIS POC.

The automated browser recording provides an actual UI run. It is a fast test recording rather than
a narrated presentation. Use the script above when recording an interview or portfolio walkthrough.

## Evidence and scope

The [validation record](VALIDATION.md) links actual test counts, browser results, and retained local
evidence. [Architecture](ARCHITECTURE.md) explains the state machine and authorization model.
[Browser checks](BROWSER_TESTS.md) and [container checks](CONTAINER_CHECKS.md) provide repeatable commands.

| Area | Implementation evidence | Boundary |
| --- | --- | --- |
| Python APIs | FastAPI controller, orders, inventory, typed contracts | Local single-worker laboratory |
| Recovery policy | Repeated evidence, bound plans, separate roles, dry-run, allowlist | Static fixture/local credentials; no enterprise SSO |
| Persistence | Transactional audit/jobs, schema upgrades, startup guard | Local SQLite; no distributed lease or tamper-proof claim |
| ITSM delivery | Mock ledger, review/retry, correlation reconciliation, optional REST adapter | Live ServiceNow remains unvalidated |
| Verification | Backend/process tests, browser UI flows, downloaded event-trace checks | Controlled faults; no production accuracy/MTTR claim |
| Delivery tooling | Local runners, real Compose scenarios, public GitHub Actions checks | Ubuntu CI and local evidence linked in validation; no production deployment |

Memory pressure is a simulated gauge/flag, not host memory exhaustion or a diagnosed real leak.
Correlation visibility is not global uniqueness or exactly-once delivery. Browser viewport checks
are not physical-device or cross-browser certification. GENESIS is complementary prior POC context;
this repository does not claim an implemented integration or formal verification proof.

This is project experience. No target job description was supplied; its requirements in the chat
were placeholders. Future resume tailoring should map the evidence above to an actual JD without
inventing employment, years of experience, cloud deployments, or production outcomes.
