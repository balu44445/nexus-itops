from copy import deepcopy
from datetime import datetime, timedelta

import pytest

from nexus.trace import check_trace
from tests.conftest import DM, OP, approve, detect, execute


def resolved_trace(lab, scenario="memory-pressure"):
    incident = detect(lab, scenario)
    approve(lab, incident)
    assert execute(lab, incident, dry_run=False).json()["incident"]["status"] == "resolved"
    return lab["api"].get(f"/api/incidents/{incident['id']}/trace", headers=OP).json()


def event(trace, name):
    return next(e for e in trace["events"] if e["event"] == name)


def codes(trace):
    result = check_trace(trace)
    assert result["valid"] is False
    return {v["code"] for v in result["violations"]}


@pytest.mark.parametrize("scenario", ["memory-pressure", "dependency-outage"])
def test_workflow_evidence_passes_for_both_real_handler_flows(lab, scenario):
    trace = resolved_trace(lab, scenario)
    result = check_trace(trace)
    assert result["valid"], result
    assert result["executions_checked"] == result["recoveries_checked"] == 1
    api_result = (
        lab["api"]
        .get(
            f"/api/incidents/{trace['incident']['id']}/verification",
            headers=OP,
        )
        .json()
    )
    assert api_result == result


def test_checker_detects_missing_prior_approval(lab):
    trace = resolved_trace(lab)
    trace["events"] = [e for e in trace["events"] if e["event"] != "plan_approved"]
    assert "execution_without_matching_approval" in codes(trace)


def test_checker_detects_reused_approval(lab):
    trace = resolved_trace(lab)
    started = deepcopy(event(trace, "remediation_started"))
    position = trace["events"].index(event(trace, "recovery_verified"))
    trace["events"].insert(position, started)
    for seq, e in enumerate(trace["events"], 1):
        e["seq"] = seq
    assert "execution_without_matching_approval" in codes(trace)


def test_checker_detects_modified_plan(lab):
    trace = resolved_trace(lab)
    event(trace, "remediation_started")["detail"]["plan"]["fault_id"] = "unapproved-fault"
    assert "execution_without_matching_approval" in codes(trace)


def test_checker_detects_missing_role_separation(lab):
    trace = resolved_trace(lab)
    event(trace, "remediation_started")["actor"] = "local-approver"
    assert "roles_not_separated" in codes(trace)


def test_checker_detects_action_mismatch(lab):
    trace = resolved_trace(lab)
    event(trace, "remediation_started")["detail"]["action"] = "run_shell"
    assert "execution_action_mismatch" in codes(trace)


def test_checker_detects_expired_approval(lab):
    trace = resolved_trace(lab)
    started = event(trace, "remediation_started")
    approved = datetime.fromisoformat(started["detail"]["approval"]["approved_at"])
    started["at"] = (approved + timedelta(minutes=10)).isoformat()
    assert "execution_outside_approval_lifetime" in codes(trace)


def test_checker_detects_resolution_without_verification(lab):
    trace = resolved_trace(lab)
    trace["events"] = [e for e in trace["events"] if e["event"] != "recovery_verified"]
    assert "resolved_without_later_recovery_evidence" in codes(trace)


def test_checker_detects_shortened_verification_policy(lab):
    trace = resolved_trace(lab)
    recovery = event(trace, "recovery_verified")["detail"]
    recovery["required_samples"] = 2
    recovery["verification"] = recovery["verification"][:2]
    trace["incident"]["verification"] = trace["incident"]["verification"][:2]
    assert "verification_policy_changed" in codes(trace)


def test_checker_detects_unhealthy_recovery_samples(lab):
    trace = resolved_trace(lab)
    event(trace, "recovery_verified")["detail"]["verification"][0]["order_status"] = 503
    assert "insufficient_healthy_consistent_samples" in codes(trace)


def test_checker_detects_changing_instances_across_recovery_samples(lab):
    trace = resolved_trace(lab)
    event(trace, "recovery_verified")["detail"]["verification"][1]["telemetry"]["boot_id"] = "other"
    assert "insufficient_healthy_consistent_samples" in codes(trace)


def test_checker_detects_incident_snapshot_disagreement(lab):
    trace = resolved_trace(lab)
    trace["incident"]["recovery_kind"] = "external_recovery"
    assert "incident_and_recovery_evidence_differ" in codes(trace)


def test_checker_rejects_external_recovery_while_an_action_is_unfinished(lab):
    trace = resolved_trace(lab)
    event(trace, "recovery_verified")["detail"]["kind"] = "external_recovery"
    trace["incident"]["recovery_kind"] = "external_recovery"
    assert "external_recovery_during_execution" in codes(trace)


def test_checker_detects_reordered_events(lab):
    trace = resolved_trace(lab)
    trace["events"] = list(reversed(trace["events"]))
    assert "non_increasing_sequence" in codes(trace)


@pytest.mark.parametrize(
    "trace",
    [None, [], {"schema": "other"}, {"schema": "nexus.trace.v1", "incident": {}, "events": []}],
)
def test_checker_fails_closed_on_malformed_input(trace):
    assert check_trace(trace)["valid"] is False


def test_pending_incident_trace_does_not_claim_execution_or_recovery(lab):
    incident = detect(lab)
    trace = lab["api"].get(f"/api/incidents/{incident['id']}/trace", headers=OP).json()
    result = check_trace(trace)
    assert result["valid"] is True
    assert result["executions_checked"] == result["recoveries_checked"] == 0
    assert result["incident_status"] == "awaiting_approval"


def test_trace_endpoint_requires_authentication(lab):
    incident = detect(lab)
    assert lab["api"].get(f"/api/incidents/{incident['id']}/trace").status_code == 401
    assert lab["api"].get(f"/api/incidents/{incident['id']}/verification").status_code == 401


@pytest.mark.parametrize(
    "scenario,service",
    [
        ("memory-pressure", "demo"),
        ("dependency-outage", "inventory"),
    ],
)
def test_restart_during_action_cannot_claim_approved_recovery(lab, monkeypatch, scenario, service):
    incident = detect(lab, scenario)
    approve(lab, incident)
    original = lab["gateway"].restore

    async def changed_instance(plan):
        await original(plan)
        lab[service].app.state.boot_id = "restarted-during-execution"

    monkeypatch.setattr(lab["gateway"], "restore", changed_instance)
    result = execute(lab, incident, dry_run=False).json()["incident"]
    assert result["status"] == "failed"
    assert result["resolved_at"] is None
    # Later stable recovery is attributed to external recovery, with no action replay.
    for _ in range(3):
        updated = lab["api"].post("/api/scan", headers=OP).json()["incident"]
    assert updated["status"] == "resolved"
    assert updated["recovery_kind"] == "external_recovery"


def test_external_recovery_also_requires_consistent_service_instances(lab):
    incident = detect(lab)
    plan = incident["plan"]
    lab["demo"].post(
        "/admin/restore-memory",
        headers=DM,
        json={
            "fault_id": plan["fault_id"],
            "boot_id": plan["boot_id"],
        },
    )
    for index in range(3):
        lab["demo"].app.state.boot_id = f"unstable-{index}"
        active = lab["api"].post("/api/scan", headers=OP).json()["incident"]
        assert active["status"] != "resolved"
    for _ in range(3):
        lab["api"].post("/api/scan", headers=OP)
    resolved = lab["api"].get(f"/api/incidents/{incident['id']}", headers=OP).json()
    assert resolved["status"] == "resolved"
    assert (
        lab["api"]
        .get(
            f"/api/incidents/{incident['id']}/verification",
            headers=OP,
        )
        .json()["valid"]
        is True
    )
