import httpx
import pytest

from tests.conftest import AP, APPROVER, DEMO, DM, OP, OPERATOR, approve, detect, execute


def test_public_console_shell_and_assets_do_not_expose_credentials(lab):
    response = lab["api"].get("/console")
    assert response.status_code == 200 and "NEXUS · Operations console" in response.text
    assert response.headers["Cache-Control"] == "no-store"
    assert "script-src 'self'" in response.headers["Content-Security-Policy"]
    assert "frame-ancestors 'none'" in response.headers["Content-Security-Policy"]
    assert response.headers["X-Frame-Options"] == "DENY"
    script = lab["api"].get("/console/assets/console.js")
    css = lab["api"].get("/console/assets/console.css")
    assert script.status_code == css.status_code == 200
    for token in [OPERATOR, APPROVER, DEMO]:
        assert token not in response.text + script.text + css.text
    assert lab["api"].get("/", follow_redirects=False).headers["location"] == "/console"
    assert lab["api"].get("/console/assets/%2e%2e/config.py").status_code == 404


@pytest.mark.parametrize("headers,role", [(OP, "operator"), (AP, "approver")])
def test_authenticated_session_reports_actual_role_without_token(lab, headers, role):
    response = lab["api"].get("/api/session", headers=headers)
    assert response.json()["role"] == role
    assert response.json()["policy"]["verification_samples"] == 3
    assert "token" not in response.text.lower()
    assert response.headers["Cache-Control"] == "no-store"
    assert lab["api"].get("/api/session").status_code == 401


def test_overview_is_read_only_and_does_not_accelerate_detection(lab):
    assert lab["api"].get("/api/overview").status_code == 401
    assert lab["api"].get("/api/overview", headers=AP).json()["healthy"]
    lab["demo"].post("/faults/memory-pressure", headers=DM)
    for _ in range(3):
        overview = lab["api"].get("/api/overview", headers=OP).json()
        assert not overview["healthy"] and overview["sample"]["order_status"] == 503
    assert lab["api"].get("/api/incidents", headers=OP).json() == []
    assert lab["api"].post("/api/scan", headers=OP).json()["incident"] is None
    assert lab["api"].post("/api/scan", headers=OP).json()["incident"]["plan"]


@pytest.mark.parametrize(
    "scenario,action,error",
    [
        ("memory-pressure", "restore_demo_memory", None),
        ("dependency-outage", "restore_inventory_availability", None),
        ("ticket-failure", "restore_demo_memory", "MockDeliveryFailure"),
        ("ticket-reconciliation", "restore_demo_memory", "MockAcknowledgementLost"),
    ],
)
def test_console_demo_choices_use_fixed_local_fault_and_delivery_modes(
    lab, scenario, action, error
):
    injected = lab["api"].post("/api/demo/incidents", headers=OP, json={"scenario": scenario})
    assert injected.status_code == 200 and injected.json()["simulated"]
    for _ in range(2):
        incident = lab["api"].post("/api/scan", headers=OP).json()["incident"]
    assert incident["plan"]["action"] == action
    assert incident["ticket_error"] == error
    assert any(
        e["event"] == "demo_fault_injected" and e["actor"] == "local-operator"
        for e in lab["engine"].store.audit()
    )


def test_demo_injection_rejects_wrong_roles_and_arbitrary_targets(lab):
    path = "/api/demo/incidents"
    assert lab["api"].post(path, json={"scenario": "memory-pressure"}).status_code == 401
    assert (
        lab["api"].post(path, headers=AP, json={"scenario": "memory-pressure"}).status_code == 403
    )
    assert lab["api"].post(path, headers=OP, json={"scenario": "run_shell"}).status_code == 422
    assert (
        lab["api"]
        .post(path, headers=OP, json={"scenario": "memory-pressure", "target": "remote"})
        .status_code
        == 422
    )
    assert lab["demo"].app.state.fault_id is None


def test_demo_injection_is_disabled_for_non_mock_adapters(lab, monkeypatch):
    monkeypatch.setattr(lab["engine"].itsm, "mode", "rest")
    response = lab["api"].post(
        "/api/demo/incidents", headers=OP, json={"scenario": "memory-pressure"}
    )
    assert response.status_code == 409
    assert lab["demo"].app.state.fault_id is None


def test_demo_injection_cannot_overlap_an_active_incident(lab):
    detect(lab)
    assert (
        lab["api"]
        .post("/api/demo/incidents", headers=OP, json={"scenario": "dependency-outage"})
        .status_code
        == 409
    )
    assert lab["inventory"].app.state.fault_id is None


def test_demo_injection_waits_for_delivery_review_even_after_service_recovery(lab):
    lab["engine"].itsm.fail_creates = 1
    incident = detect(lab)
    approve(lab, incident)
    execute(lab, incident, dry_run=False)
    assert lab["demo"].get("/orders").status_code == 200
    assert (
        lab["api"]
        .post("/api/demo/incidents", headers=OP, json={"scenario": "memory-pressure"})
        .status_code
        == 409
    )


def test_unconfirmed_demo_injection_restores_fault_flags_and_redacts_errors(lab, monkeypatch):
    async def unconfirmed(scenario):
        raise httpx.ReadTimeout("sensitive details must not appear")

    monkeypatch.setattr(lab["gateway"], "inject_fault", unconfirmed)
    response = lab["api"].post(
        "/api/demo/incidents", headers=OP, json={"scenario": "ticket-failure"}
    )
    assert response.status_code == 502
    assert lab["engine"].itsm.fail_creates == 0
    events = lab["api"].get("/api/audit", headers=OP).text
    assert "ReadTimeout" in events and "sensitive details" not in events
