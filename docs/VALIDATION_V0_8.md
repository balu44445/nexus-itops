# Validation record — v0.8

Performed December 15, 2026 (America/New_York). All operational checks used isolated local Python
services and mock ITSM. No production infrastructure, paid service, or live ServiceNow was used.

## Backend and harness checks

**210 tests passed**, zero failures, errors, or skips, in a fresh Python 3.13 environment on macOS
arm64. The console reported 32.57 seconds; the [JUnit-derived summary](evidence/v0.8-tests.json)
retains the measured duration and runtime. Ruff checks/formatting, JavaScript syntax, and dependency
consistency passed. The upstream Starlette TestClient deprecation warning remains.

The existing detection, policy, health verification, persistence, schema upgrade, process ownership,
delivery, reconciliation, metrics, trace, and container-harness cases pass. Source-tree execution
was used; an installable wheel was not built in this checkpoint.

## Real Chromium browser regression

**9 browser cases passed**, with zero failures, errors, or skips. The final console run reported
105.19 seconds. The [browser report](evidence/v0.8-browser.json) retains actual browser/library
versions, JUnit duration, viewport sizes, and per-case page/network error metadata.

The four scenarios ran at desktop (1440×1000) and narrow (390×844) viewports. A separate ninth case
covered cancellation, Escape, disconnect, reload, and empty browser storage. Observed outcomes:

- Injection, preview, approval, execution, delivery retry, and ticket attachment used visible UI
  controls and confirmation dialogs against real local services.
- Operator execution remained disabled before approval and until preview after reconnecting.
  Approver access offered authorization without an execution control.
- Both recovery runbooks resolved the intended fault and displayed three verification samples.
- The failed-create scenario required duplicate-risk acknowledgement, then recorded create/note
  attempt counts of **2/1**. The acknowledgement-loss scenario attached the existing ticket and
  retained create/note attempt counts of **1/1**.
- Every recovery case exported an actual browser download. The downloaded application event trace
  passed the offline workflow checker. Retained examples: [memory](evidence/v0.8-browser-memory-trace.json)
  and [reconciliation](evidence/v0.8-browser-reconciliation-trace.json).
- The tests recorded **zero browser page errors and zero unexpected external page requests**.
  No tested layout had horizontal document overflow. Reload/disconnect cleared access, the token
  input, and loaded records; cookies/local storage/session storage stayed empty.
- Screenshot review identified crowded audit/delivery metadata. Separators were added and all nine
  cases were rerun successfully against the final rendering.

Each case owned a temporary database/ledger, loopback ports, three service processes, and a fresh
browser context. Public fixture credentials were passed through env; the ordinary `.env` and user
Chrome profile were excluded. Detection used a shorter fixture sampling interval. Native browser
sandboxing stayed enabled. Fixtures closed contexts/video files and stopped their owned services.

Actual UI artifacts: [console screenshot](assets/console.png), [memory recovery recording](assets/browser-demo.webm),
and [ticket reconciliation recording](assets/reconciliation-demo.webm). These are fast automated UI
recordings, not narrated presentations. Full browser network traces/HARs were not captured.

## Remaining execution limits

The actual [container preflight](evidence/v0.8-container-preflight.json) again reported
**blocked / DockerCLIUnavailable**, runtime **not_run**, exit **2**. No image build, container
networking/volume test, or container restart result is claimed. This repository still has no Git
remote configured, and the new browser CI job plus existing CI jobs have not been executed remotely.

Only the pinned Chromium build was tested locally. Narrow viewport coverage is not a physical-phone
or cross-browser test. Live ServiceNow, enterprise identity, distributed execution, production load,
real host memory exhaustion, and formal GENESIS integration remain outside validated scope.
No browser test duration establishes production MTTR, diagnosis accuracy, or an SLA.

## Previous checkpoints

Historical validation: [v0.7](VALIDATION_V0_7.md), [v0.6](VALIDATION_V0_6.md),
[v0.5](VALIDATION_V0_5.md), [v0.4](VALIDATION_V0_4.md), [v0.3](VALIDATION_V0_3.md),
[v0.2](VALIDATION_V0_2.md), [v0.1](VALIDATION_V0_1.md).
