"""Check recorded workflow consistency; this is not a tamper-proof evidence system or GENESIS."""

import math
from datetime import datetime

from nexus import __version__
from nexus.models import Approval, Incident, Observation, Plan, verified_samples


def envelope(incident: Incident, events: list[dict]) -> dict:
    return {
        "schema": "nexus.trace.v1",
        "version": __version__,
        "incident": incident.model_dump(),
        "events": events,
    }


def check_trace(trace: dict) -> dict:
    violations = []
    executions = recoveries = 0
    last_seq = 0
    pending = running = last_recovery = None
    last_recovery_seq = last_execution_seq = 0

    def fail(code, seq=None):
        violations.append({"code": code, "seq": seq})

    try:
        if not isinstance(trace, dict) or trace.get("schema") != "nexus.trace.v1":
            raise ValueError("Unsupported schema")
        incident = Incident.model_validate(trace["incident"])
        events = trace["events"]
        if not isinstance(events, list) or any(not isinstance(e, dict) for e in events):
            raise ValueError("Invalid events")
    except (KeyError, ValueError, TypeError):
        return {
            "valid": False,
            "violations": [{"code": "invalid_trace", "seq": None}],
            "executions_checked": 0,
            "recoveries_checked": 0,
        }
    if not events or events[0].get("event") != "incident_detected":
        fail("missing_incident_detection")
    for event in events:
        seq = event.get("seq")
        if not isinstance(seq, int) or isinstance(seq, bool) or seq <= last_seq:
            fail("non_increasing_sequence", seq)
            continue
        last_seq = seq
        if event.get("incident_id") != incident.id:
            fail("wrong_incident", seq)
        detail = event.get("detail", {})
        if not isinstance(detail, dict):
            fail("invalid_event_detail", seq)
            continue
        name = event.get("event")
        if name == "plan_replaced":
            pending = None
        elif name == "plan_approved":
            try:
                plan = Plan.model_validate(detail["plan"])
                approval = Approval.model_validate(detail["approval"])
                if (
                    approval.actor != event.get("actor")
                    or approval.actor != "local-approver"
                    or approval.plan_id != plan.id
                    or detail["plan_id"] != plan.id
                ):
                    raise ValueError("Approval identity mismatch")
                pending = (plan, approval)
            except (KeyError, ValueError, TypeError):
                fail("invalid_approval_snapshot", seq)
                pending = None
        elif name == "remediation_started":
            executions += 1
            last_execution_seq = seq
            running = None
            try:
                plan = Plan.model_validate(detail["plan"])
                approval = Approval.model_validate(detail["approval"])
                policy = detail["policy"]
                required = policy["verification_samples"]
                ttl = policy["approval_ttl_seconds"]
                if (
                    not isinstance(required, int)
                    or isinstance(required, bool)
                    or required < 2
                    or not isinstance(ttl, (int, float))
                    or isinstance(ttl, bool)
                    or not math.isfinite(ttl)
                    or ttl <= 0
                ):
                    raise ValueError("Invalid recorded policy")
                if pending != (plan, approval):
                    fail("execution_without_matching_approval", seq)
                if (
                    event.get("actor") != "local-operator"
                    or approval.actor == event.get("actor")
                    or approval.actor != "local-approver"
                ):
                    fail("roles_not_separated", seq)
                age = (
                    datetime.fromisoformat(event["at"])
                    - datetime.fromisoformat(approval.approved_at)
                ).total_seconds()
                if not 0 <= age <= ttl:
                    fail("execution_outside_approval_lifetime", seq)
                if detail.get("action") != plan.action:
                    fail("execution_action_mismatch", seq)
                running = (plan, required)
            except (KeyError, ValueError, TypeError, OverflowError):
                fail("invalid_execution_snapshot", seq)
            pending = None  # Every approval can authorize at most one execution.
        elif name in {"remediation_failed", "verification_failed", "execution_interrupted"}:
            running = None
        elif name == "recovery_verified":
            recoveries += 1
            try:
                required = detail["required_samples"]
                if not isinstance(required, int) or isinstance(required, bool) or required < 2:
                    raise ValueError("Invalid recovery policy")
                samples = [Observation.model_validate(o) for o in detail["verification"]]
                kind = detail["kind"]
                expected = None
                if kind == "approved_remediation":
                    if running is None:
                        fail("remediation_recovery_without_execution", seq)
                    else:
                        expected, executed_required = running
                        if executed_required != required:
                            fail("verification_policy_changed", seq)
                elif kind == "external_recovery" and running is not None:
                    fail("external_recovery_during_execution", seq)
                elif kind != "external_recovery":
                    raise ValueError("Unknown recovery kind")
                if not verified_samples(samples, required, expected):
                    fail("insufficient_healthy_consistent_samples", seq)
                last_recovery = (samples, kind)
                last_recovery_seq = seq
            except (KeyError, ValueError, TypeError):
                fail("invalid_recovery_snapshot", seq)
            pending = running = None
    if incident.status == "resolved":
        if last_recovery is None or last_recovery_seq <= last_execution_seq:
            fail("resolved_without_later_recovery_evidence")
        elif (incident.verification, incident.recovery_kind) != last_recovery:
            fail("incident_and_recovery_evidence_differ")
    elif last_recovery is not None:
        fail("recovery_recorded_but_incident_not_resolved")
    return {
        "valid": not violations,
        "incident_id": incident.id,
        "incident_status": incident.status,
        "events_checked": len(events),
        "executions_checked": executions,
        "recoveries_checked": recoveries,
        "violations": violations,
        "scope": "application audit consistency; not tamper proof",
    }
