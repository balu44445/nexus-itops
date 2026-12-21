const $ = (id) => document.getElementById(id);
const state = {
  authMode: "local", authReady: false,
  token: "", session: null, overview: null, incidents: [], selectedId: null,
  incident: null, jobs: [], audit: [], verification: null, tab: "evidence",
  busy: false, epoch: 0, refreshing: null, previewKey: null, reconciliation: null,
  acknowledgements: new Set(), limit: 25, updated: null, awaitingFault: null,
};
const labels = {
  awaiting_approval: "Awaiting approval", approved: "Approved", remediating: "Recovering",
  resolved: "Resolved", failed: "Needs attention", manual_review: "Manual review",
  pending: "Pending", in_flight: "In flight", delivered: "Delivered",
  needs_review: "Needs review", waiting_for_create: "Waiting for ticket",
};
const tones = {
  resolved: "good", delivered: "good", approved: "good", awaiting_approval: "warning",
  manual_review: "warning", failed: "bad", needs_review: "warning",
};
function element(tag, attributes = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attributes)) {
    if (key === "class") node.className = value;
    else if (key === "onclick") node.addEventListener("click", value);
    else if (key === "disabled") node.disabled = value;
    else if (value !== null && value !== undefined) node.setAttribute(key, String(value));
  }
  for (const child of children.flat()) {
    if (child === null || child === undefined) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
}
const badge = (status, label = labels[status] || status) =>
  element("span", { class: `badge ${tones[status] || "muted"}` }, label);
const text = (value, fallback = "Not available") => value === null || value === undefined ? fallback : value;
const when = (value) => value ? new Date(value).toLocaleString([], { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", second: "2-digit" }) : "Not recorded";
const short = (value) => value ? String(value).slice(0, 8) : "—";
const operator = () => state.session?.role === "operator";
const planKey = () => `${state.selectedId}:${state.incident?.plan?.id}`;
const jobKey = (job) => `${job.id}:${job.attempts}:${job.status}`;
const button = (label, run, style = "secondary", disabled = false) =>
  element("button", { class: `button ${style}`, onclick: run, disabled: disabled || state.busy }, label);
const section = (title, ...content) => element("section", { class: "section" }, element("h3", {}, title), content);
const fact = (label, value) => element("div", { class: "fact" }, element("span", { class: "fact-label" }, label), element("div", { class: "fact-value" }, value));
const raw = (title, value) => element("details", {}, element("summary", {}, title), element("pre", {}, JSON.stringify(value, null, 2)));
function notify(message, kind = "info") {
  $("message").className = `message ${kind === "error" ? "error" : kind === "success" ? "success" : ""}`;
  $("message").textContent = message;
}
async function api(path, options = {}, explicitToken = state.token) {
  const headers = { ...(options.body ? { "Content-Type": "application/json" } : {}) };
  if (state.authMode === "oidc") {
    if (options.method && options.method !== "GET") headers["X-Nexus-CSRF"] = state.session?.csrf_token || "";
  } else headers["X-Nexus-Token"] = explicitToken;
  const response = await fetch(path, { ...options, headers, cache: "no-store", credentials: state.authMode === "oidc" ? "same-origin" : "omit", signal: AbortSignal.timeout(20000) });
  const data = await response.json();
  if (!response.ok) {
    const detail = typeof data.detail === "string" ? data.detail : "The request was not accepted. Refresh and review the current state.";
    const error = new Error(detail);
    error.status = response.status;
    throw error;
  }
  return data;
}
const post = (path, body = {}) => api(path, { method: "POST", body: JSON.stringify(body) });
function disconnect(showMessage = true) {
  state.epoch += 1;
  state.token = ""; state.session = null; state.overview = null; state.incidents = [];
  state.selectedId = null; state.incident = null; state.jobs = []; state.audit = [];
  state.verification = null; state.previewKey = null; state.reconciliation = null;
  state.awaitingFault = null; state.acknowledgements.clear(); state.updated = null;
  $("access-token").value = ""; $("control-reason").value = "";
  if ($("action-dialog").open) $("action-dialog").close();
  pendingAction = null;
  render();
  if (showMessage) notify("Disconnected. Credentials and incident data were cleared from this tab.");
}
async function refresh() {
  if (!state.token || state.busy || state.refreshing || $("action-dialog").open) return state.refreshing;
  const epoch = state.epoch;
  state.refreshing = (async () => {
    try {
      const [overview, incidents] = await Promise.all([
        api("/api/overview"), api(`/api/incidents?limit=${state.limit}`),
      ]);
      if (epoch !== state.epoch) return;
      if (state.awaitingFault) {
        const found = incidents.find((i) => i.plan?.fault_id === state.awaitingFault);
        if (found) {
          state.selectedId = found.id; state.awaitingFault = null; state.tab = "evidence";
          notify("Incident detected. Review the evidence and the proposed recovery plan.");
        }
      }
      if (!state.selectedId && incidents.length) state.selectedId = incidents[0].id;
      let details = [null, [], [], null];
      if (state.selectedId) {
        const path = `/api/incidents/${encodeURIComponent(state.selectedId)}`;
        details = await Promise.all([api(path), api(path + "/tickets"), api(`/api/audit?incident_id=${encodeURIComponent(state.selectedId)}&limit=200`), api(path + "/verification")]);
      }
      if (epoch !== state.epoch) return;
      if (state.overview?.controls?.revision !== overview.controls?.revision) state.previewKey = null;
      state.overview = overview; state.incidents = incidents;
      [state.incident, state.jobs, state.audit, state.verification] = details;
      if (state.previewKey !== planKey()) state.previewKey = null;
      if (!state.jobs.some((j) => j.operation === "create" && j.status === "needs_review")) state.reconciliation = null;
      const validAcknowledgements = new Set(state.jobs.map(jobKey));
      state.acknowledgements = new Set([...state.acknowledgements].filter((k) => validAcknowledgements.has(k)));
      state.updated = new Date();
      render();
    } catch (error) {
      if (epoch !== state.epoch) return;
      state.overview = null;
      if (error.status === 401) disconnect(false);
      render(); notify(error.message, "error");
    }
  })().finally(() => { state.refreshing = null; });
  return state.refreshing;
}
async function refreshAfterCurrent() {
  if (state.refreshing) await state.refreshing;
  await refresh();
}
async function mutate(run, completed) {
  if (state.busy || !state.token) return;
  state.busy = true; state.epoch += 1; render();
  try {
    const result = await run();
    completed?.(result);
  } catch (error) {
    if (error.status === 401) disconnect(false);
    notify(error.message, "error");
  } finally {
    state.busy = false; render(); await refreshAfterCurrent();
  }
}
let pendingAction = null;
function confirmAction(title, description, label, run, completed) {
  $("dialog-title").textContent = title;
  $("dialog-body").textContent = description;
  $("dialog-confirm").textContent = label;
  pendingAction = () => mutate(run, completed);
  $("action-dialog").showModal();
}
$("dialog-cancel").addEventListener("click", () => { pendingAction = null; $("action-dialog").close(); });
$("action-dialog").addEventListener("cancel", () => { pendingAction = null; });
$("dialog-confirm").addEventListener("click", () => {
  const action = pendingAction; pendingAction = null; $("action-dialog").close(); action?.();
});
$("access-form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const token = $("access-token").value.trim();
  if (!token || state.busy) return;
  disconnect(false); state.busy = true; render();
  try {
    const session = await api("/api/session", {}, token);
    state.token = token; state.session = session; state.epoch += 1;
    notify(`Connected as ${session.role}. Approval and execution use separate credentials.`, "success");
  } catch (error) { notify(error.message, "error"); }
  finally { state.busy = false; render(); await refreshAfterCurrent(); }
});
$("disconnect").addEventListener("click", async () => {
  if (state.authMode === "oidc") {
    try {
      const response = await fetch("/auth/logout", { method: "POST", credentials: "same-origin", headers: { "X-Nexus-CSRF": state.session.csrf_token }, cache: "no-store" });
      if (!response.ok) throw new Error("Sign-out failed. Try again.");
    } catch (error) { notify(error.message, "error"); return; }
  }
  disconnect();
});
$("refresh").addEventListener("click", refreshAfterCurrent);
$("older").addEventListener("click", () => { state.limit = Math.min(state.limit + 25, 250); refreshAfterCurrent(); });
$("inject").addEventListener("click", () => {
  const scenario = $("scenario").value;
  const label = $("scenario").selectedOptions[0].textContent;
  confirmAction("Inject a demo incident?", `${label} will deliberately degrade the isolated order service. Recovery still requires a separate approval and an operator execution. Only mock ITSM is allowed.`, "Inject demo incident",
    () => post("/api/demo/incidents", { scenario }), (result) => {
      state.awaitingFault = result.fault_id; state.selectedId = null; state.previewKey = null;
      state.reconciliation = null; state.acknowledgements.clear();
      notify("Demo fault injected. Waiting for two consistent detection samples.");
    });
});
function selectIncident(id) {
  if (state.busy) return;
  state.epoch += 1; state.selectedId = id; state.incident = null;
  state.tab = "evidence"; state.previewKey = null; state.reconciliation = null;
  state.acknowledgements.clear(); render(); refreshAfterCurrent();
}
function renderMetrics() {
  const sample = state.overview?.sample;
  const counters = state.overview?.counters;
  const delivery = state.overview?.delivery;
  const t = sample?.telemetry;
  const d = sample?.dependency;
  const orderHealthy = sample?.health_status === 200 && sample?.order_status === 200 && t && !t.fault && t.memory_percent < 90;
  const inventoryHealthy = d?.health_status === 200 && d?.stock_status === 200 && d?.telemetry && !d.telemetry.fault;
  const cards = [
    ["Order service", sample ? orderHealthy ? "Healthy" : "Degraded" : "—", sample ? orderHealthy ? "good" : "warning" : "", sample ? `Health ${text(sample.health_status, "unavailable")} · Orders ${text(sample.order_status, "unavailable")}` : "Connect for live probe results", t ? `Synthetic memory ${t.memory_percent}%` : "No telemetry sample"],
    ["Inventory", sample ? inventoryHealthy ? "Healthy" : "Degraded" : "—", sample ? inventoryHealthy ? "good" : "warning" : "", sample ? `Health ${text(d?.health_status, "unavailable")} · Stock ${text(d?.stock_status, "unavailable")}` : "Independent dependency probes", "Local dependency"],
    ["Open incidents", counters ? counters.nexus_incidents_total - counters.nexus_recoveries_verified_total : "—", "", counters ? `${counters.nexus_incidents_total} detected · ${counters.nexus_recoveries_verified_total} resolved` : "No incident data loaded", counters ? `${counters.nexus_policy_denials_total} policy blocks recorded` : "Approval-gated recovery"],
    ["Delivery review", delivery ? delivery.nexus_ticket_jobs_needs_review : "—", delivery?.nexus_ticket_jobs_needs_review ? "warning" : "", delivery ? `${delivery.nexus_ticket_jobs_pending} pending · ${delivery.nexus_ticket_jobs_waiting_for_create} waiting for ticket` : "No delivery data loaded", delivery ? `${delivery.nexus_ticket_jobs_in_flight} in flight` : "Durable ticket jobs"],
  ];
  $("metrics").replaceChildren(...cards.map(([title, value, tone, description, extra]) =>
    element("article", { class: "metric-card" }, element("div", { class: "metric-top" }, title), element("div", { class: `metric-value ${tone}` }, value), element("p", { class: "muted-text" }, description), element("p", { class: "muted-text" }, extra))));
}
function renderList() {
  $("incident-count").textContent = state.incidents.length ? `${state.incidents.length} loaded` : "";
  $("incident-list").replaceChildren(...(state.incidents.length ? state.incidents.map((incident) =>
    element("button", { class: `incident-button ${incident.id === state.selectedId ? "selected" : ""}`, onclick: () => selectIncident(incident.id), disabled: state.busy, "aria-pressed": incident.id === state.selectedId },
      element("div", { class: "incident-row" }, element("span", { class: "incident-title" }, "Order service"), element("span", { class: "incident-code" }, short(incident.id))),
      element("div", { class: "incident-row" }, badge(incident.status), incident.ticket_error ? badge("needs_review", "Delivery review") : null),
      element("span", { class: "incident-time" }, when(incident.created_at)))) :
    [element("p", { class: "empty-small" }, state.token ? state.overview?.controls?.demo_controls_enabled ? "No incidents yet. Inject a demo failure to begin." : "No incidents recorded. Detected failures will appear here." : "Connect to load incident history.")]));
  $("older").hidden = state.incidents.length < state.limit || state.limit >= 250;
  $("older").disabled = state.busy;
}
function renderEvidence(incident) {
  const rows = incident.evidence.map((o) => element("tr", {},
    element("td", {}, when(o.observed_at)), element("td", {}, text(o.order_status, "Unavailable")),
    element("td", {}, text(o.dependency?.stock_status, "Unavailable")),
    element("td", {}, o.telemetry ? `${o.telemetry.memory_percent}%` : "Unavailable")));
  const result = [section("Diagnosis", element("p", { class: "diagnosis" }, incident.diagnosis)),
    section("Detection evidence", element("div", { class: "table-wrap" }, element("table", {},
      element("thead", {}, element("tr", {}, ["Observed", "Orders HTTP", "Stock HTTP", "Synthetic memory"].map((v) => element("th", { scope: "col" }, v)))), element("tbody", {}, rows))),
      raw("Inspect recorded observations", incident.evidence))];
  if (incident.verification.length) result.push(section("Recovery evidence", element("div", { class: "callout" }, `${incident.verification.length} samples recorded · ${incident.recovery_kind === "approved_remediation" ? "Approved remediation" : incident.recovery_kind === "external_recovery" ? "External recovery" : "Recovery not verified"}`), raw("Inspect recovery samples", incident.verification)));
  if (state.verification) result.push(section("Workflow audit", element("div", { class: `callout ${state.verification.valid ? "good" : "warning"}` }, state.verification.valid ? `Recorded workflow is consistent. ${state.verification.executions_checked} execution(s), ${state.verification.recoveries_checked} verified recovery record(s).` : "Recorded workflow has violations. Review the audit evidence."), element("p", { class: "hint" }, "Consistency describes the recorded workflow; it does not by itself mean the incident is resolved.")));
  return result;
}
function renderRunbook(incident) {
  if (!incident.plan) return [element("div", { class: "callout warning" }, "No allowlisted runbook matches this incident. Review the evidence manually.")];
  const plan = incident.plan;
  const path = `/api/incidents/${encodeURIComponent(incident.id)}`;
  const command = { plan_id: plan.id, action: plan.action };
  const content = [section("Proposed recovery", element("p", { class: "diagnosis" }, plan.description),
    element("div", { class: "grid-two action-row" }, fact("Target", plan.target), fact("Action", element("code", {}, plan.action))), raw("Inspect plan binding", plan))];
  if (incident.status === "resolved") return [...content, element("div", { class: "callout good" }, "This incident is resolved. The recovery action cannot be executed again.")];
  const actions = element("div", { class: "action-row" });
  if (operator()) {
    actions.append(button("Preview recovery", () => mutate(() => post(path + "/remediate", { ...command, dry_run: true }), (result) => {
      if (!result.dry_run || result.changed !== false) throw new Error("The preview did not confirm an unchanged service.");
      state.previewKey = planKey(); notify("Dry-run complete. No recovery action was performed.", "success");
    })));
    actions.append(button("Execute approved recovery", () => confirmAction("Execute approved recovery?", `${plan.description}\nTarget: ${plan.target}\nThe server will recheck the plan, approval, and service instances before one allowlisted action.`, "Execute recovery", () => post(path + "/remediate", { ...command, dry_run: false }), (result) => {
      state.previewKey = null;
      notify(result.incident.status === "resolved" ? "Recovery verified. Review the recorded health samples and delivery state." : "Recovery did not verify. Review the evidence before a new approval.", result.incident.status === "resolved" ? "success" : "error");
    }), "warning", incident.status !== "approved" || state.previewKey !== planKey() || !state.overview?.controls?.execution_enabled));
    content.push(element("p", { class: "hint" }, "Preview this plan first. Execution requires approval from the separate approver credential."));
  } else {
    actions.append(button(incident.status === "approved" ? "Renew plan approval" : "Approve this plan", () => confirmAction("Approve this exact plan?", `${plan.description}\nTarget: ${plan.target}\nThis authorizes the current plan only. An operator must separately execute it.`, "Approve plan", () => post(path + "/approve", { plan_id: plan.id }), () => notify("Plan approved. Connect with the operator credential to preview and execute recovery.", "success")), "primary", !["awaiting_approval", "approved", "failed"].includes(incident.status)));
    content.push(element("p", { class: "hint" }, "Approvers can authorize the plan. They cannot execute the recovery action."));
  }
  content.push(section("Authorization", incident.approval ? element("div", { class: "callout good" }, `Approved by ${incident.approval.actor} at ${when(incident.approval.approved_at)}. The server enforces the ${state.session.policy.approval_ttl_seconds}-second approval lifetime.`) : element("div", { class: "callout" }, "No unconsumed approval is currently recorded."), actions));
  if (state.previewKey === planKey()) content.push(element("div", { class: "callout good" }, "Dry-run checked this plan. The service was left unchanged."));
  return content;
}
function renderDelivery(incident) {
  if (!state.jobs.length) return [element("p", { class: "hint" }, "No durable delivery jobs are recorded for this incident.")];
  const path = `/api/incidents/${encodeURIComponent(incident.id)}`;
  const content = [];
  if (incident.ticket) content.push(section("Ticket reference", element("div", { class: "grid-two" }, fact("Number", incident.ticket.number), fact("Record ID", element("code", {}, incident.ticket.sys_id)))));
  for (const job of state.jobs) {
    const card = element("article", { class: "delivery-job" }, element("div", { class: "incident-row" }, element("h3", {}, job.operation === "create" ? "Create ticket" : "Recovery note"), badge(job.status)),
      element("div", { class: "delivery-meta" }, [`${job.attempts} claimed attempt(s)`, job.adapter_identity, `Updated ${when(job.updated_at)}`].join(" · ")));
    if (job.error) card.append(element("p", { class: "mono" }, job.error));
    if (job.status === "waiting_for_create") card.append(element("p", { class: "hint" }, "The recovery note will wait until a ticket reference is confirmed."));
    if (job.status === "needs_review" && operator()) {
      const sameAdapter = job.adapter_identity === state.session.adapter_identity;
      if (!sameAdapter || ["LegacyTicketOriginUnknown", "TicketOriginChanged", "TicketModeChanged"].includes(job.error)) {
        card.append(element("div", { class: "callout warning" }, "The original ticket origin is not confirmed for this adapter. Restore or reconcile the original instance configuration before delivery."));
      } else {
        if (job.operation === "create") {
          card.append(element("div", { class: "action-row" }, button("Look for existing ticket", () => mutate(() => post(path + "/tickets/reconcile", {}), (result) => {
            state.reconciliation = result; state.acknowledgements.clear();
            notify(result.candidate ? "A visible match was found. Review its ID before attachment." : result.reason === "no_visible_match" ? "No visible ticket was found. Review the instance before retrying." : "The lookup is ambiguous or incomplete. Keep this delivery in review.");
          }))));
          const found = state.reconciliation;
          if (found?.candidate) {
            card.append(element("div", { class: "callout" }, element("strong", {}, found.candidate.number), element("p", { class: "mono" }, found.candidate.sys_id), element("p", {}, "A single visible correlation match was returned. Attachment will repeat the lookup and can enable the waiting recovery note."),
              element("div", { class: "action-row" }, button("Attach existing ticket", () => confirmAction("Attach the existing ticket?", `Ticket: ${found.candidate.number}\nRecord: ${found.candidate.sys_id}\nThe server will repeat the lookup and require this exact ID. No new ticket create is sent; a waiting recovery note can become eligible.`, "Attach ticket", () => post(path + "/tickets/reconcile", { dry_run: false, expected_sys_id: found.candidate.sys_id }), (result) => {
                state.reconciliation = null;
                notify(result.attached ? "Existing ticket attached without another create attempt." : "The match is no longer unique. Delivery remains in review.", result.attached ? "success" : "error");
              }), "primary"))));
          } else if (found) card.append(element("div", { class: "callout warning" }, found.reason === "no_visible_match" ? "No visible match. Permissions or eventual consistency can hide records; absence is not a global guarantee." : "Conflicting or incomplete evidence. A new create is blocked."));
        }
        const mayRetry = job.operation === "recovery_note" || state.reconciliation?.reason === "no_visible_match";
        if (mayRetry) {
          const key = jobKey(job);
          const retryButton = button("Retry reviewed delivery", () => confirmAction("Retry this delivery?", "The earlier request may have succeeded without an acknowledgement. This can repeat a write. The original adapter and current policy checks still apply.", "Retry delivery", () => post(path + "/tickets/retry", { operation: job.operation, acknowledge_possible_duplicate: true }), () => {
            state.acknowledgements.clear(); state.reconciliation = null; notify("Reviewed retry completed. Inspect the returned delivery status.");
          }), "warning", !state.acknowledgements.has(key));
          const check = element("input", { type: "checkbox", "aria-label": "Acknowledge possible duplicate delivery" });
          check.checked = state.acknowledgements.has(key); check.disabled = state.busy;
          check.addEventListener("change", () => { if (check.checked) state.acknowledgements.add(key); else state.acknowledgements.delete(key); retryButton.disabled = !check.checked || state.busy; });
          card.append(element("label", { class: "check" }, check, "I reviewed the instance and acknowledge possible duplicate delivery."), element("div", { class: "action-row" }, retryButton));
        }
      }
    }
    content.push(card);
  }
  if (operator() && state.jobs.some((j) => j.status === "pending")) content.push(button("Dispatch pending jobs", () => mutate(() => post("/api/tickets/flush"), () => notify("Eligible pending jobs were dispatched. Review their current status."))));
  content.push(element("p", { class: "hint" }, "Ticket delivery is separate from verified service recovery. A delivered create cannot be retried."));
  return content;
}
function renderAudit() {
  return [element("p", { class: "hint" }, `Showing the first ${state.audit.length} events for this incident. Export the full trace for all recorded evidence.`), element("div", { class: "audit-list" }, state.audit.map((event) => element("article", { class: "audit-item" }, element("div", { class: "audit-title" }, event.event.replaceAll("_", " ")), element("div", { class: "audit-meta" }, [`#${event.seq}`, event.actor, when(event.at)].join(" · ")), raw("Event details", event.detail))))];
}
async function exportTrace() {
  try {
    const trace = await api(`/api/incidents/${encodeURIComponent(state.selectedId)}/trace`);
    const url = URL.createObjectURL(new Blob([JSON.stringify(trace, null, 2)], { type: "application/json" }));
    const link = element("a", { href: url, download: `nexus-trace-${state.selectedId.replaceAll(/[^a-zA-Z0-9-]/g, "")}.json` });
    document.body.append(link); link.click(); link.remove(); setTimeout(() => URL.revokeObjectURL(url), 1000);
  } catch (error) { notify(error.message, "error"); }
}
function renderDetail() {
  const incident = state.incident;
  if (!incident || !state.token) {
    $("incident-panel").replaceChildren(element("div", { class: "empty" }, element("div", { class: "empty-mark", "aria-hidden": "true" }, "N"), element("h2", {}, state.selectedId ? "Loading incident evidence" : "A clear path from failure to recovery"), element("p", {}, state.token ? state.overview?.controls?.demo_controls_enabled ? "Select an incident, or inject a controlled demo failure. NEXUS will collect evidence, propose a constrained runbook, and wait for the right approval." : "Select an incident to inspect its evidence, proposed recovery, and approval state." : "Connect to inspect live incidents. Operator and approver credentials remain separate throughout the recovery flow.")));
    return;
  }
  const tabs = element("div", { class: "tabs", role: "tablist", "aria-label": "Incident views" }, ["evidence", "runbook", "delivery", "audit"].map((name) => element("button", { class: "tab", role: "tab", "aria-selected": state.tab === name, onclick: () => { state.tab = name; renderDetail(); } }, name[0].toUpperCase() + name.slice(1))));
  const renderers = { evidence: () => renderEvidence(incident), runbook: () => renderRunbook(incident), delivery: () => renderDelivery(incident), audit: renderAudit };
  $("incident-panel").replaceChildren(
    element("div", { class: "detail-heading" }, element("div", {}, badge(incident.status), element("h2", {}, "Order service incident"), element("p", { class: "mono" }, incident.id), element("p", { class: "muted-text" }, `Detected ${when(incident.created_at)}${incident.resolved_at ? ` · Resolved ${when(incident.resolved_at)}` : ""}`)), button("Export trace", exportTrace)),
    tabs, element("div", { class: "tab-content", role: "tabpanel" }, renderers[state.tab]()));
}
function changeExecution(paused) {
  const control = state.overview?.controls;
  const reason = $("control-reason").value.trim();
  if (!control || reason.length < 8) { notify("Enter a reason of at least eight characters.", "error"); return; }
  const revision = control.revision;
  confirmAction(paused ? "Pause new recovery actions?" : "Resume recovery actions?",
    "This control affects new remediation starts. In-flight actions finish verification; detection and ticket delivery continue. Resuming does not approve a plan.",
    paused ? "Pause execution" : "Resume execution",
    () => post("/api/controls/execution", {paused, expected_revision: revision, reason}),
    () => { state.previewKey = null; $("control-reason").value = ""; notify(paused ? "New recovery execution paused." : "Execution resumed. Each plan still needs separate approval."); });
}
$("pause-execution").addEventListener("click", () => changeExecution(true));
$("resume-execution").addEventListener("click", () => changeExecution(false));
function renderExecutionControls() {
  const control = state.overview?.controls;
  $("execution-controls").hidden = !state.token || !control;
  if (!control) return;
  $("execution-state").textContent = !control.deployment_allows_execution ? "Execution disabled by deployment" : control.paused ? "Recovery execution paused" : "Recovery execution available";
  $("execution-hint").textContent = `${control.reason}. New actions only; detection and ticket delivery continue.`;
  $("pause-execution").hidden = control.paused;
  $("pause-execution").disabled = state.busy || !control.deployment_allows_execution;
  $("resume-execution").hidden = !control.paused || operator();
  $("resume-execution").disabled = state.busy || !control.deployment_allows_execution;
  $("control-reason").disabled = state.busy || !control.deployment_allows_execution;
}
function render() {
  $("role").textContent = state.session ? state.session.role === "operator" ? "Operator" : "Approver" : state.busy ? "Connecting" : "Disconnected";
  $("role").className = `badge ${state.session ? "good" : "muted"}`;
  $("connect").hidden = !!state.token; $("disconnect").hidden = !state.token;
  $("sso-login").hidden = state.authMode !== "oidc" || !!state.token;
  $("access-form").hidden = state.authMode === "oidc" && !state.token;
  $("connect").hidden = state.authMode === "oidc" || !!state.token;
  $("access-token").hidden = state.authMode === "oidc" || !!state.token;
  $("disconnect").textContent = state.authMode === "oidc" ? "Sign out of NEXUS" : "Disconnect";
  $("access-token").disabled = state.busy; $("connect").disabled = state.busy || !state.authReady;
  $("disconnect").disabled = state.busy; $("refresh").disabled = !state.token || state.busy;
  $("scenario").disabled = !state.overview?.controls?.demo_controls_enabled || !operator() || state.busy || state.session?.itsm_mode !== "mock";
  const openIncident = state.overview && state.overview.counters.nexus_incidents_total > state.overview.counters.nexus_recoveries_verified_total;
  const deliveryWaiting = state.overview && Object.values(state.overview.delivery).some((count) => count > 0);
  $("inject").disabled = !state.overview?.controls?.demo_controls_enabled || !operator() || state.busy || state.session?.itsm_mode !== "mock" || !state.overview?.healthy || openIncident || deliveryWaiting;
  $("demo-hint").textContent = !state.token ? "Connect with operator access to start a controlled demo." : !operator() ? "Approver access can review and authorize plans; operator access starts demos." : !state.overview?.controls?.demo_controls_enabled ? "Fault injection is disabled by deployment configuration." : state.session.itsm_mode !== "mock" ? "Fault injection is disabled outside local mock ITSM mode." : openIncident ? "Finish the current incident before starting another demo." : deliveryWaiting ? "Finish pending delivery and review jobs before another demo." : !state.overview?.healthy ? "Both services must be healthy before a new demo." : "Inject one controlled failure, then recover it through the approval flow.";
  $("updated").textContent = state.updated ? `Last refreshed ${state.updated.toLocaleTimeString()} · Read-only live view` : state.token ? "Loading live state…" : "Live data requires console access.";
  $("footer-mode").textContent = state.session ? `v${state.session.version} · ${state.session.itsm_mode === "mock" ? "Mock ITSM" : "Sandbox adapter"}` : state.authMode === "oidc" ? "Short-lived HttpOnly session cookie" : "No credentials stored in the browser";
  renderMetrics(); renderExecutionControls(); renderList(); renderDetail();
}
fetch("/health", { cache: "no-store", credentials: "omit" }).then((response) => response.json()).then((data) => {
  $("environment").textContent = `${data.mode === "local-staging" ? "Local staging" : "Local lab"} · ${data.itsm_mode === "mock" ? "Mock ITSM" : "Sandbox adapter"} · v${data.version}`;
}).catch(() => { $("environment").textContent = "Backend unavailable"; });
setInterval(() => { if ($("auto-refresh").checked) refresh(); }, 5000);
render();
async function initializeAuth() {
  try {
    const response = await fetch("/auth/config", { cache: "no-store", credentials: "same-origin" });
    if (!response.ok) throw new Error("Could not load sign-in configuration.");
    const config = await response.json();
    if (!["local", "oidc"].includes(config.mode)) throw new Error("Unsupported sign-in configuration.");
    state.authMode = config.mode; state.authReady = true;
    if (config.mode === "oidc") {
      $("access-hint").textContent = "Sign in with your assigned operator or approver account. Sessions expire after a short interval; use separate accounts for approval and execution.";
      try {
        state.session = await api("/api/session"); state.token = "session";
        await refresh();
      } catch (error) { if (error.status !== 401) throw error; }
    }
    render();
  } catch (error) { notify(error.message, "error"); }
}
initializeAuth();
