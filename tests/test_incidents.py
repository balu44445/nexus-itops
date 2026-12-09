import asyncio
from datetime import UTC, datetime, timedelta

import httpx

from nexus.models import Observation
from tests.conftest import AP, DM, OP, approve, command, detect, execute


def test_first_end_to_end_incident(lab):
    incident = detect(lab)
    assert incident["status"] == "awaiting_approval"
    assert len(incident["evidence"]) == 2
    assert all(e["telemetry"]["memory_percent"] == 96 for e in incident["evidence"])
    assert incident["ticket"]["mode"] == "mock"
    assert execute(lab, incident, dry_run=False).status_code == 409
    preview = execute(lab, incident).json()
    assert preview["dry_run"] and not preview["changed"]
    assert lab["demo"].get("/orders").status_code == 503
    approve(lab, incident)
    result = execute(lab, incident, dry_run=False).json()["incident"]
    assert result["status"] == "resolved"
    assert result["recovery_kind"] == "approved_remediation"
    assert len(result["verification"]) == 3
    assert all(o["order_status"] == 200 for o in result["verification"])
    assert lab["demo"].get("/orders").status_code == 200
    assert lab["demo"].get("/metrics").text.endswith("demo_restore_total 1\n")
    events = lab["api"].get("/api/audit", headers=OP).json()
    assert [e["event"] for e in events] == [
        "incident_detected",
        "ticket_queued",
        "ticket_delivery_started",
        "ticket_created",
        "policy_denied",
        "dry_run",
        "plan_approved",
        "remediation_started",
        "recovery_verified",
        "ticket_queued",
        "ticket_delivery_started",
        "ticket_recovery_noted",
    ]
    assert (
        next(e for e in events if e["event"] == "plan_approved")["actor"]
        != next(e for e in events if e["event"] == "remediation_started")["actor"]
    )
    metrics = lab["api"].get("/metrics").text
    assert "nexus_recoveries_verified_total 1" in metrics


def test_healthy_and_transient_failure_do_not_open_incident(lab):
    api = lab["api"]
    assert api.post("/api/scan", headers=OP).json()["incident"] is None
    fault = lab["demo"].post("/faults/memory-pressure", headers=DM).json()
    api.post("/api/scan", headers=OP)
    telemetry = lab["demo"].get("/telemetry", headers=DM).json()
    lab["demo"].post(
        "/admin/restore-memory",
        headers=DM,
        json={"fault_id": fault["fault_id"], "boot_id": telemetry["boot_id"]},
    )
    api.post("/api/scan", headers=OP)
    assert api.get("/api/incidents", headers=OP).json() == []


def test_repeated_failure_is_deduplicated(lab):
    incident = detect(lab)
    for _ in range(5):
        assert lab["api"].post("/api/scan", headers=OP).json()["incident"]["id"] == incident["id"]
    assert len(lab["api"].get("/api/incidents", headers=OP).json()) == 1


def test_new_fault_after_recovery_creates_new_incident(lab):
    first = detect(lab)
    approve(lab, first)
    execute(lab, first, dry_run=False)
    second = detect(lab)
    assert second["id"] != first["id"]
    assert second["plan"]["fault_id"] != first["plan"]["fault_id"]


def test_unknown_failure_has_no_executable_plan(lab, monkeypatch):
    async def unknown():
        return Observation(health_status=None, order_status=None, errors=["ConnectError"])

    monkeypatch.setattr(lab["gateway"], "observe", unknown)
    for _ in range(2):
        result = lab["api"].post("/api/scan", headers=OP).json()["incident"]
    assert result["status"] == "manual_review"
    assert result["plan"] is None
    assert (
        lab["api"]
        .post(
            f"/api/incidents/{result['id']}/remediate",
            headers=OP,
            json={"plan_id": "anything", "action": "restore_demo_memory", "dry_run": False},
        )
        .status_code
        == 409
    )


def test_failed_verification_does_not_claim_recovery(lab, monkeypatch):
    incident = detect(lab)
    approve(lab, incident)

    async def no_effect(plan):
        return None

    monkeypatch.setattr(lab["gateway"], "restore", no_effect)
    result = execute(lab, incident, dry_run=False).json()["incident"]
    assert result["status"] == "failed"
    assert result["resolved_at"] is None
    assert result["approval"] is None
    assert execute(lab, incident, dry_run=False).status_code == 409


def test_action_failure_is_recorded(lab, monkeypatch):
    incident = detect(lab)
    approve(lab, incident)

    async def fail(plan):
        raise httpx.ConnectError("secret detail must not be recorded")

    monkeypatch.setattr(lab["gateway"], "restore", fail)
    assert execute(lab, incident, dry_run=False).json()["incident"]["status"] == "failed"
    events = lab["api"].get("/api/audit", headers=OP).text
    assert "ConnectError" in events and "secret detail" not in events


def test_duplicate_execution_cannot_repeat_mutation(lab):
    incident = detect(lab)
    approve(lab, incident)
    execute(lab, incident, dry_run=False)
    assert execute(lab, incident, dry_run=False).status_code == 409
    assert "demo_restore_total 1" in lab["demo"].get("/metrics").text


def test_expired_approval_is_denied(lab):
    incident = detect(lab)
    approve(lab, incident)
    stored = lab["engine"].get(incident["id"])
    stored.approval.approved_at = (datetime.now(UTC) - timedelta(minutes=10)).isoformat()
    lab["engine"].store.save(stored, "test", "fixture_expired_approval")
    response = execute(lab, incident, dry_run=False)
    assert response.status_code == 409
    assert "expired" in response.text
    assert lab["demo"].get("/orders").status_code == 503


def test_stale_plan_is_denied_and_new_fault_requires_new_approval(lab):
    incident = detect(lab)
    approve(lab, incident)
    old_plan = incident["plan"]
    lab["demo"].post(
        "/admin/restore-memory",
        headers=DM,
        json={
            "fault_id": old_plan["fault_id"],
            "boot_id": old_plan["boot_id"],
        },
    )
    lab["demo"].post("/faults/memory-pressure", headers=DM)
    assert execute(lab, incident, dry_run=False).status_code == 409
    for _ in range(2):
        updated = lab["api"].post("/api/scan", headers=OP).json()["incident"]
    assert updated["id"] == incident["id"]
    assert updated["plan"]["id"] != old_plan["id"]
    assert updated["approval"] is None
    assert execute(lab, updated, dry_run=False).status_code == 409
    events = lab["api"].get("/api/audit", headers=OP).json()
    original = next(e for e in events if e["event"] == "incident_detected")
    assert original["detail"]["plan"]["fault_id"] == old_plan["fault_id"]
    assert original["detail"]["evidence"][0]["telemetry"]["fault_id"] == old_plan["fault_id"]


def test_external_recovery_requires_multiple_healthy_samples(lab):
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
    api = lab["api"]
    for _ in range(2):
        result = api.post("/api/scan", headers=OP).json()["incident"]
        assert result["status"] != "resolved"
    result = api.post("/api/scan", headers=OP).json()["incident"]
    assert result["status"] == "resolved"
    assert result["recovery_kind"] == "external_recovery"


def test_concurrent_execution_only_mutates_once(lab):
    incident = detect(lab)
    approve(lab, incident)
    engine = lab["engine"]

    async def race():
        args = (
            incident["id"],
            incident["plan"]["id"],
            "restore_demo_memory",
            False,
            "local-operator",
        )
        return await asyncio.gather(
            engine.remediate(*args),
            engine.remediate(*args),
            return_exceptions=True,
        )

    results = asyncio.run(race())
    assert sum(isinstance(r, dict) for r in results) == 1
    assert "demo_restore_total 1" in lab["demo"].get("/metrics").text


def test_itsm_failure_does_not_block_local_recovery(lab, monkeypatch):
    async def broken(incident):
        raise httpx.ConnectTimeout("unreachable")

    monkeypatch.setattr(lab["engine"].itsm, "create", broken)
    incident = detect(lab)
    assert incident["ticket_error"] == "ConnectTimeout"
    approve(lab, incident)
    assert execute(lab, incident, dry_run=False).json()["incident"]["status"] == "resolved"


def test_role_separation_and_authentication(lab):
    incident = detect(lab)
    api = lab["api"]
    assert api.get("/api/incidents").status_code == 401
    assert (
        api.post(
            f"/api/incidents/{incident['id']}/approve",
            headers=OP,
            json={"plan_id": incident["plan"]["id"]},
        ).status_code
        == 403
    )
    assert (
        api.post(
            f"/api/incidents/{incident['id']}/remediate",
            headers=AP,
            json=command(incident, dry_run=False),
        ).status_code
        == 403
    )
    assert lab["demo"].post("/faults/memory-pressure").status_code == 401


def test_arbitrary_actions_and_extra_input_are_rejected(lab):
    incident = detect(lab)
    api = lab["api"]
    path = f"/api/incidents/{incident['id']}/remediate"
    body = command(incident, dry_run=False)
    body["action"] = "run_shell"
    assert api.post(path, headers=OP, json=body).status_code == 409
    body = command(incident, dry_run=False, command="rm something")
    assert api.post(path, headers=OP, json=body).status_code == 422
    assert "demo_restore_total 0" in lab["demo"].get("/metrics").text


def test_tokens_do_not_appear_in_api_output(lab):
    detect(lab)
    output = "".join(
        lab["api"].get(p, headers=OP).text
        for p in [
            "/api/incidents",
            "/api/audit",
            "/metrics",
            "/openapi.json",
        ]
    )
    for secret in [*OP.values(), *AP.values(), *DM.values()]:
        assert secret not in output
