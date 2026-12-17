# Local operations console

Start `python scripts/local.py`, then open `http://127.0.0.1:8000/console`.
Custom Python ports use `NEXUS_PORT` instead of 8000. Compose includes the same route.
There is no frontend installation or build step.

## Demonstrate recovery

1. Read the generated `.env` locally. Connect with `NEXUS_OPERATOR_TOKEN`; keep it out of recordings.
   The input is masked and cleared after connection.
2. Choose **Memory pressure**, select **Inject demo incident**, and confirm. Detection requires two
   consecutive matching observations. The console refreshes every five seconds. **Refresh** only
   reads state; it does not advance detection.
3. **Evidence** shows failing order probes, healthy inventory, synthetic memory, fault/boot IDs, and
   logs. Expand recorded observations for full payloads.
4. Open **Runbook** and select **Preview recovery**. Dry-run records an event and leaves the service
   degraded. Execution remains disabled without approval.
5. Disconnect and connect with `NEXUS_APPROVER_TOKEN`. Review and confirm **Approve this plan**.
   Approval binds the current plan and lasts five minutes.
6. Reconnect as operator, preview the plan, and confirm **Execute approved recovery**. The server
   rechecks evidence, consumes approval, and invokes one fixed recovery endpoint.
7. Confirm **Resolved**, healthy service cards, and three recovery samples in **Evidence**. Inspect
   **Delivery** and **Audit**. **Export trace** downloads the full JSON record for the offline checker.

Try **Inventory outage** after recovery. Orders really call the separate inventory API. Independent
failing probes select `restore_inventory_availability`, rather than the memory runbook.

## Demonstrate uncertain ticket delivery

**Lost ticket acknowledgement** saves one mock record but loses its response. The incident opens
while ticket creation stays in review. Recover through the separate roles above, or reconcile first;
service recovery and ticket delivery are separate outcomes.

In **Delivery**, select **Look for existing ticket**. Inspect the number and record ID, then confirm
**Attach existing ticket**. The server repeats the lookup and requires that exact ID. A unique
visible match attaches without another create request; a waiting recovery note becomes eligible.
Confirm one create attempt and one delivered recovery-note attempt.

**Ticket delivery failure** instead fails before saving a mock record. Look for existing tickets
first. Only no-visible-match evidence exposes the duplicate-risk acknowledgement and reviewed retry.
Absent visible records do not prove global uniqueness. Ambiguous or incomplete lookup stays in
review. See [the reconciliation contract](RECONCILIATION.md).

## Access and limits

- Tokens stay in tab memory. Disconnect and reload clear access and records. No application cookies,
  browser storage, external scripts, or remote assets are used. Keep generated tokens private.
- The public shell contains no operational records. API role checks remain authoritative even if a
  client changes its controls. Static credentials do not establish two independent people or SSO.
- Approvers review and approve. Operators inject mock-only scenarios, preview and execute approved
  actions, and review delivery. Injection requires healthy services, no active incident, and no
  unfinished delivery jobs; it cannot accept a custom host, command, or action.
- Approval can expire between refreshes. Changed faults, service restarts, consumed approval, and
  stale plans can block execution. Read the message and refresh before proceeding.
- Audit loads the first 200 events; export retains the complete incident sequence. The console
  loads up to 250 recent incidents; use API pagination for older history.
- Losing the browser connection does not stop the controller. Restart the launcher if necessary,
  then reconnect. Keep this single-worker laboratory bound to loopback.

Connected roles also have [durable execution controls](PRODUCTION_READINESS.md): either role can
pause new recovery starts with a reason, while only an approver can resume. Deployment-disabled
execution and demo injection remain disabled. Local/browser CI evidence is recorded in
[VALIDATION.md](VALIDATION.md). Enterprise identity, distributed workers, and live ServiceNow remain
future work.
