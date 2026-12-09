import asyncio
from dataclasses import replace

import httpx
import pytest
from pydantic import ValidationError

from nexus.config import local_inventory_url
from nexus.models import DEPENDENCY_ACTION, Plan
from tests.conftest import AP, DM, OP, approve, command, detect, execute


def test_dependency_outage_end_to_end_with_distinct_runbook(lab):
    incident = detect(lab, "dependency-outage")
    assert incident["status"] == "awaiting_approval"
    plan = incident["plan"]
    assert plan["action"] == DEPENDENCY_ACTION
    assert plan["target"] == "demo-inventory"
    assert "inventory dependency outage" in incident["diagnosis"]
    for observation in incident["evidence"]:
        assert observation["telemetry"]["memory_percent"] == 24
        assert observation["order_error"] == "inventory_unavailable"
        assert observation["dependency"]["health_status"] == 503
        assert observation["dependency"]["stock_status"] == 503
        assert observation["dependency"]["telemetry"]["fault_id"] == plan["fault_id"]
    assert execute(lab, incident, dry_run=False).status_code == 409
    assert execute(lab, incident).json()["changed"] is False
    assert lab["inventory"].get("/stock").status_code == 503
    assert lab["demo"].get("/orders").json()["error"] == "inventory_unavailable"
    approve(lab, incident)
    result = execute(lab, incident, dry_run=False).json()["incident"]
    assert result["status"] == "resolved"
    assert len(result["verification"]) == 3
    assert all(o["dependency"]["stock_status"] == 200 for o in result["verification"])
    assert lab["demo"].get("/orders").status_code == 200
    assert "inventory_restore_total 1" in lab["inventory"].get("/metrics").text
    assert "demo_restore_total 0" in lab["demo"].get("/metrics").text
    assert execute(lab, incident, dry_run=False).status_code == 409


def test_wrong_runbook_and_wrong_role_cannot_restore_inventory(lab):
    incident = detect(lab, "dependency-outage")
    approve(lab, incident)
    path = f"/api/incidents/{incident['id']}/remediate"
    assert (
        lab["api"]
        .post(
            path,
            headers=OP,
            json={
                **command(incident, dry_run=False),
                "action": "restore_demo_memory",
            },
        )
        .status_code
        == 409
    )
    assert (
        lab["api"].post(path, headers=AP, json=command(incident, dry_run=False)).status_code == 403
    )
    assert lab["inventory"].get("/stock").status_code == 503


def test_overlapping_faults_require_manual_review(lab):
    lab["demo"].post("/faults/memory-pressure", headers=DM)
    lab["inventory"].post("/faults/dependency-outage", headers=DM)
    for _ in range(2):
        incident = lab["api"].post("/api/scan", headers=OP).json()["incident"]
    assert incident["status"] == "manual_review"
    assert incident["plan"] is None
    assert lab["inventory"].app.state.restores == lab["demo"].app.state.restores == 0


def test_unreachable_dependency_is_unknown_not_the_injected_fault(lab, monkeypatch):
    async def unreachable(*args, **kwargs):
        raise httpx.ConnectError("unavailable local dependency")

    monkeypatch.setattr(lab["gateway"].inventory, "get", unreachable)
    for _ in range(2):
        incident = lab["api"].post("/api/scan", headers=OP).json()["incident"]
    assert incident["status"] == "manual_review"
    assert incident["plan"] is None
    evidence = incident["evidence"][-1]
    assert evidence["order_error"] == "inventory_unavailable"
    assert evidence["dependency"]["telemetry"] is None
    assert "ConnectError" in str(evidence["dependency"]["errors"])


def test_changed_inventory_instance_invalidates_approval(lab):
    incident = detect(lab, "dependency-outage")
    approve(lab, incident)
    lab["inventory"].app.state.boot_id = "new-inventory-instance"
    assert execute(lab, incident, dry_run=False).status_code == 409
    assert lab["inventory"].app.state.restores == 0


def test_changed_order_instance_also_invalidates_dependency_plan(lab):
    incident = detect(lab, "dependency-outage")
    approve(lab, incident)
    lab["demo"].app.state.boot_id = "new-order-instance"
    assert execute(lab, incident, dry_run=False).status_code == 409


def test_fault_family_change_revokes_prior_approval(lab):
    first = detect(lab)
    approve(lab, first)
    memory = first["plan"]
    lab["demo"].post(
        "/admin/restore-memory",
        headers=DM,
        json={
            "fault_id": memory["fault_id"],
            "boot_id": memory["boot_id"],
        },
    )
    lab["inventory"].post("/faults/dependency-outage", headers=DM)
    assert execute(lab, first, dry_run=False).status_code == 409
    for _ in range(2):
        updated = lab["api"].post("/api/scan", headers=OP).json()["incident"]
    assert updated["id"] == first["id"]
    assert updated["plan"]["action"] == DEPENDENCY_ACTION
    assert updated["plan"]["id"] != first["plan"]["id"]
    assert updated["approval"] is None
    assert execute(lab, updated, dry_run=False).status_code == 409


def test_dependency_plan_needs_consistent_fault_across_detection_window(lab):
    lab["inventory"].post("/faults/dependency-outage", headers=DM)
    lab["api"].post("/api/scan", headers=OP)
    lab["inventory"].app.state.fault_id = "replacement-fault"
    incident = lab["api"].post("/api/scan", headers=OP).json()["incident"]
    assert incident["plan"] is None
    updated = lab["api"].post("/api/scan", headers=OP).json()["incident"]
    assert updated["plan"]["fault_id"] == "replacement-fault"
    assert updated["status"] == "awaiting_approval"


def test_successful_inventory_action_is_insufficient_if_orders_still_fail(lab, monkeypatch):
    incident = detect(lab, "dependency-outage")
    approve(lab, incident)
    original_restore = lab["gateway"].restore

    async def add_second_failure(plan):
        await original_restore(plan)
        await lab["gateway"].client.post("/faults/memory-pressure", headers=DM)

    monkeypatch.setattr(lab["gateway"], "restore", add_second_failure)
    result = execute(lab, incident, dry_run=False).json()["incident"]
    assert result["status"] == "failed"
    assert result["resolved_at"] is None
    assert all(o["dependency"]["stock_status"] == 200 for o in result["verification"])
    assert all(o["order_status"] == 503 for o in result["verification"])


def test_inventory_controls_require_token_and_reject_stale_restore(lab):
    assert lab["inventory"].post("/faults/dependency-outage").status_code == 401
    assert lab["inventory"].get("/telemetry").status_code == 401
    incident = detect(lab, "dependency-outage")
    plan = incident["plan"]
    response = lab["inventory"].post(
        "/admin/restore-availability",
        headers=DM,
        json={
            "fault_id": plan["fault_id"],
            "boot_id": "wrong-instance",
        },
    )
    assert response.status_code == 409


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com",
        "http://10.0.0.1",
        "http://inventory@evil.test",
        "http://localhost/path",
        "http://inventory?redirect=evil",
        "http://demo:8001",
    ],
)
def test_inventory_origin_is_allowlisted(url):
    with pytest.raises(ValueError):
        local_inventory_url(url)


def test_settings_reject_remote_inventory(lab):
    with pytest.raises(ValueError):
        replace(lab["config"], inventory_url="https://example.com")


def test_plan_model_rejects_action_target_mismatch():
    with pytest.raises(ValidationError):
        Plan(action=DEPENDENCY_ACTION, target="demo-orders", fault_id="f", boot_id="b")


def test_old_incident_history_remains_readable():
    import json
    from pathlib import Path

    from nexus.models import Incident

    report = json.loads(
        (Path(__file__).resolve().parents[1] / "docs/evidence/local-http-run.json").read_text()
    )
    old = Incident.model_validate(report["incident"])
    assert old.status == "resolved"
    assert old.plan.order_boot_id is None
    assert old.evidence[0].dependency is None


def test_gateway_refuses_restore_to_wrong_target_even_if_plan_is_bypassed(lab):
    # Test defense in depth against an in-memory plan built without validation.
    bad = Plan.model_construct(
        action=DEPENDENCY_ACTION, target="demo-orders", fault_id="f", boot_id="b"
    )
    with pytest.raises(ValueError):
        asyncio.run(lab["gateway"].restore(bad))
