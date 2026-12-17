import asyncio
import time
from dataclasses import replace

import pytest
from fastapi.testclient import TestClient

from nexus.app import create_app
from nexus.config import Settings
from nexus.itsm import MockServiceNow
from nexus.models import ExecutionControlRequest
from nexus.store import Store
from tests.conftest import AP, APPROVER, DEMO, OP, OPERATOR, approve, detect, execute

PATH = "/api/controls/execution"


def change(api, paused, headers=OP, revision=None):
    if revision is None:
        revision = api.get(PATH, headers=headers).json()["revision"]
    return api.post(
        PATH,
        headers=headers,
        json={
            "paused": paused,
            "expected_revision": revision,
            "reason": "Reviewed staging control change",
        },
    )


def test_staging_defaults_disable_side_effects_without_changing_demo_defaults():
    for profile, enabled in [("demo", True), ("staging", False)]:
        settings = Settings(OPERATOR, APPROVER, DEMO, profile=profile)
        assert settings.execution_enabled is enabled
        assert settings.demo_controls_enabled is enabled
    with pytest.raises(ValueError, match="NEXUS_PROFILE"):
        Settings(OPERATOR, APPROVER, DEMO, profile="production")


@pytest.mark.parametrize(
    "variable", ["NEXUS_EXECUTION_ENABLED", "NEXUS_DEMO_CONTROLS_ENABLED", "NEXUS_MONITOR_ENABLED"]
)
@pytest.mark.parametrize("value", ["yes", "1", "", "tru"])
def test_malformed_environment_flags_fail_startup(monkeypatch, variable, value):
    for key, token in [
        ("NEXUS_OPERATOR_TOKEN", OPERATOR),
        ("NEXUS_APPROVER_TOKEN", APPROVER),
        ("DEMO_ADMIN_TOKEN", DEMO),
    ]:
        monkeypatch.setenv(key, token)
    monkeypatch.setenv(variable, value)
    with pytest.raises(ValueError, match=variable):
        Settings.from_env()


@pytest.mark.parametrize("field", ["poll_seconds", "verification_delay", "approval_ttl_seconds"])
@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_nonfinite_timing_cannot_disable_readiness_or_expiry_bounds(field, value):
    with pytest.raises(ValueError, match="Invalid detection"):
        Settings(OPERATOR, APPROVER, DEMO, **{field: value})


def test_staging_environment_defaults_and_explicit_capability(monkeypatch):
    for key, token in [
        ("NEXUS_OPERATOR_TOKEN", OPERATOR),
        ("NEXUS_APPROVER_TOKEN", APPROVER),
        ("DEMO_ADMIN_TOKEN", DEMO),
    ]:
        monkeypatch.setenv(key, token)
    monkeypatch.setenv("NEXUS_PROFILE", "staging")
    monkeypatch.delenv("NEXUS_EXECUTION_ENABLED", raising=False)
    monkeypatch.delenv("NEXUS_DEMO_CONTROLS_ENABLED", raising=False)
    assert not Settings.from_env().execution_enabled
    monkeypatch.setenv("NEXUS_EXECUTION_ENABLED", "true")
    assert Settings.from_env().execution_enabled
    assert not Settings.from_env().demo_controls_enabled


def test_only_authenticated_roles_can_read_or_pause_and_only_approver_resumes(lab):
    api = lab["api"]
    assert api.get(PATH).status_code == 401
    assert (
        api.post(
            PATH, json={"paused": True, "expected_revision": 0, "reason": "Emergency pause"}
        ).status_code
        == 401
    )
    paused = change(api, True).json()
    assert paused["paused"] and not paused["execution_enabled"]
    assert change(api, False).status_code == 403
    resumed = change(api, False, AP).json()
    assert resumed["execution_enabled"] and resumed["revision"] > paused["revision"]
    assert lab["engine"].store.active() is None  # Resuming never creates or approves a plan.


def test_stale_resume_cannot_override_a_newer_pause(lab):
    api = lab["api"]
    first = change(api, True).json()
    second = change(api, True).json()
    response = change(api, False, AP, first["revision"])
    assert response.status_code == 409
    assert api.get(PATH, headers=AP).json()["revision"] == second["revision"]
    assert api.get(PATH, headers=AP).json()["paused"]


def test_pause_keeps_dry_run_and_approval_but_blocks_restore_and_consumption(lab):
    incident = detect(lab)
    approve(lab, incident)
    change(lab["api"], True)
    assert execute(lab, incident).json()["changed"] is False
    assert execute(lab, incident, dry_run=False).status_code == 409
    current = lab["engine"].get(incident["id"])
    assert current.approval and current.status == "approved"
    assert lab["demo"].get("/orders").status_code == 503
    assert not any(
        e["event"] == "remediation_started" for e in lab["engine"].store.audit(incident["id"])
    )
    assert "nexus_execution_enabled 0" in lab["api"].get("/metrics").text
    change(lab["api"], False, AP)
    assert execute(lab, incident, dry_run=False).json()["incident"]["status"] == "resolved"


def test_pause_arriving_during_fresh_evidence_check_prevents_action(lab, monkeypatch):
    incident = detect(lab)
    approve(lab, incident)
    original = lab["gateway"].observe

    async def paused_during_observation():
        observation = await original()
        lab["engine"].set_execution_control(
            ExecutionControlRequest(
                paused=True,
                expected_revision=0,
                reason="Pause during preflight review",
            ),
            "local-operator",
        )
        return observation

    monkeypatch.setattr(lab["gateway"], "observe", paused_during_observation)
    assert execute(lab, incident, dry_run=False).status_code == 409
    assert lab["engine"].get(incident["id"]).approval is not None
    assert lab["demo"].get("/orders").status_code == 503


def test_pause_during_started_action_allows_verification_but_blocks_next_start(lab, monkeypatch):
    incident = detect(lab)
    approve(lab, incident)
    restore = lab["gateway"].restore

    async def restore_then_pause(plan):
        await restore(plan)
        lab["engine"].set_execution_control(
            ExecutionControlRequest(
                paused=True,
                expected_revision=0,
                reason="Pause while action is in flight",
            ),
            "local-operator",
        )

    monkeypatch.setattr(lab["gateway"], "restore", restore_then_pause)
    assert execute(lab, incident, dry_run=False).json()["incident"]["status"] == "resolved"
    assert lab["engine"].controls()["paused"]


def test_paused_detection_and_ticket_delivery_continue(lab):
    change(lab["api"], True)
    incident = detect(lab)
    jobs = lab["engine"].store.ticket_jobs(incident["id"])
    assert len(jobs) == 1 and jobs[0]["status"] == "delivered"
    assert incident["status"] == "awaiting_approval"


def test_deployment_disable_cannot_be_overridden_and_injection_cannot_mutate(lab):
    engine = lab["engine"]
    engine.settings = replace(
        engine.settings, profile="staging", execution_enabled=False, demo_controls_enabled=False
    )
    assert change(lab["api"], False, AP).status_code == 409
    assert (
        lab["api"]
        .post("/api/demo/incidents", headers=OP, json={"scenario": "ticket-failure"})
        .status_code
        == 403
    )
    assert lab["demo"].app.state.fault_id is None
    assert engine.itsm.fail_creates == 0
    incident = detect(lab)
    approve(lab, incident)
    assert execute(lab, incident, dry_run=False).status_code == 409
    assert execute(lab, incident).json()["changed"] is False


@pytest.mark.parametrize(
    "payload",
    [
        {"paused": "false", "expected_revision": 0, "reason": "Valid reason text"},
        {"paused": True, "expected_revision": True, "reason": "Valid reason text"},
        {"paused": True, "expected_revision": 0, "reason": "        "},
        {"paused": True, "expected_revision": 0, "reason": "First line\nSecond line"},
        {"paused": True, "expected_revision": 0, "reason": "Valid reason text", "target": "remote"},
    ],
)
def test_control_requests_require_typed_revision_and_bounded_reason(lab, payload):
    assert lab["api"].post(PATH, headers=OP, json=payload).status_code == 422
    assert lab["engine"].controls()["revision"] == 0


def test_pause_survives_store_and_controller_reopen(lab, tmp_path):
    config = replace(lab["config"], db_path=str(tmp_path / "reopened.db"))
    with TestClient(create_app(config, lab["gateway"], MockServiceNow())) as api:
        paused = change(api, True).json()
    with TestClient(create_app(config, lab["gateway"], MockServiceNow())) as api:
        control = api.get(PATH, headers=OP).json()
        assert control["paused"] and control["revision"] == paused["revision"]
        assert api.get("/api/overview", headers=OP).json()["controls"]["paused"]


def test_control_and_audit_append_roll_back_together(tmp_path, monkeypatch):
    store = Store(str(tmp_path / "control.db"))
    try:
        original = store._event

        def failed_event(*args):
            original(*args)
            raise RuntimeError("Simulated failed transaction")

        monkeypatch.setattr(store, "_event", failed_event)
        with pytest.raises(RuntimeError):
            store.set_execution_control(True, 0, "Pause with a failed append", "local-operator")
        assert store.execution_control()["revision"] == 0
        assert store.audit() == []
    finally:
        store.close()


@pytest.mark.parametrize(
    "detail",
    [
        {"version": 2, "paused": False, "reason": "future"},
        {"version": True, "paused": False, "reason": "Invalid version type"},
        {"version": 1, "paused": "false", "reason": "wrong type"},
        [],
    ],
)
def test_unknown_or_corrupt_control_fails_closed(lab, detail):
    lab["engine"].store.event(None, "system", "execution_control_changed", detail)
    controls = lab["engine"].controls()
    assert controls["paused"] and not controls["execution_enabled"] and controls["invalid"]


def test_liveness_and_readiness_are_separate_with_disabled_workers(lab):
    assert lab["api"].get("/health").status_code == 200
    response = lab["api"].get("/ready")
    assert response.status_code == 503
    assert response.json()["checks"] == {"database": True, "monitor": False, "ticket_worker": False}
    assert response.headers["Cache-Control"] == "no-store"


def test_unreadable_database_is_not_ready_and_error_details_stay_private(lab, monkeypatch):
    class BrokenDatabase:
        def execute(self, statement):
            raise RuntimeError("Private storage failure detail")

    monkeypatch.setattr(lab["engine"].store, "db", BrokenDatabase())
    response = lab["api"].get("/ready")
    assert response.status_code == 503 and not response.json()["checks"]["database"]
    assert "Private storage" not in response.text


def test_live_workers_are_ready_while_target_is_unhealthy_and_execution_paused(lab, tmp_path):
    settings = replace(
        lab["config"], db_path=str(tmp_path / "ready.db"), monitor_enabled=True, poll_seconds=0.05
    )
    app = create_app(settings, lab["gateway"], MockServiceNow())
    with TestClient(app) as api:
        deadline = time.monotonic() + 3
        while api.get("/ready").status_code != 200 and time.monotonic() < deadline:
            time.sleep(0.01)
        assert api.get("/ready").status_code == 200
        change(api, True)
        api.post("/api/demo/incidents", headers=OP, json={"scenario": "memory-pressure"})
        assert api.get("/api/overview", headers=OP).json()["healthy"] is False
        assert api.get("/ready").status_code == 200
        app.state.last_monitor_success = time.monotonic() - 100

        # Run on the application loop so a healthy monitor cannot replace the injected stale value.
        async def stale_check():
            app.state.last_monitor_success = time.monotonic() - 100
            return await next(
                route.endpoint for route in app.routes if getattr(route, "path", None) == "/ready"
            )()

        result = api.portal.call(stale_check)
        assert result.status_code == 503
        assert api.get("/health").status_code == 200


def test_readiness_fails_for_dead_delivery_worker(lab, tmp_path):
    settings = replace(
        lab["config"],
        db_path=str(tmp_path / "dead-worker.db"),
        monitor_enabled=True,
        poll_seconds=0.05,
    )
    app = create_app(settings, lab["gateway"], MockServiceNow())
    with TestClient(app) as api:

        async def stop_worker():
            app.state.delivery_task.cancel()
            try:
                await app.state.delivery_task
            except asyncio.CancelledError:
                pass

        api.portal.call(stop_worker)
        assert api.get("/ready").status_code == 503
        assert api.get("/health").status_code == 200
