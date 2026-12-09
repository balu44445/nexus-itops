import asyncio
import sqlite3
import time
from dataclasses import replace

import httpx
import pytest
from fastapi.testclient import TestClient

from nexus.app import create_app
from nexus.engine import Engine
from nexus.itsm import MockDeliveryFailure, MockServiceNow
from nexus.models import Incident
from nexus.store import Store
from tests.conftest import AP, OP, approve, detect, execute


def jobs(lab, incident):
    return lab["api"].get(f"/api/incidents/{incident['id']}/tickets", headers=OP).json()


def test_injected_mock_outage_fails_once_without_network_then_recovers():
    adapter = MockServiceNow(fail_creates=1)
    incident = Incident(status="manual_review", diagnosis="Fixture", evidence=[])
    with pytest.raises(MockDeliveryFailure):
        asyncio.run(adapter.create(incident))
    assert asyncio.run(adapter.create(incident))["mode"] == "mock"
    assert adapter.fail_creates == 0


def retry(lab, incident, operation="create", acknowledged=True, headers=None):
    return lab["api"].post(
        f"/api/incidents/{incident['id']}/tickets/retry",
        headers=headers or OP,
        json={"operation": operation, "acknowledge_possible_duplicate": acknowledged},
    )


def test_ticket_intent_is_atomic_with_incident_and_audit(tmp_path):
    store = Store(str(tmp_path / "atomic.db"))
    store.db.execute(
        "CREATE TRIGGER block_ticket BEFORE INSERT ON ticket_jobs "
        "BEGIN SELECT RAISE(ABORT, 'fixture rejection'); END"
    )
    incident = Incident(status="manual_review", diagnosis="Fixture", evidence=[])
    with pytest.raises(sqlite3.IntegrityError):
        store.save(
            incident,
            "monitor",
            "incident_detected",
            ticket_operation="create",
            adapter_identity="mock:local",
        )
    assert store.get(incident.id) is None
    assert store.audit() == []
    store.close()


def test_pending_job_survives_reopen_and_delivers_once(lab, tmp_path):
    path = str(tmp_path / "outbox.db")
    store = Store(path)
    incident = Incident(status="manual_review", diagnosis="Fixture", evidence=[])
    store.save(
        incident,
        "monitor",
        "incident_detected",
        ticket_operation="create",
        adapter_identity="mock:local",
    )
    store.close()
    reopened = Store(path)
    engine = Engine(lab["config"], reopened, lab["gateway"], MockServiceNow())
    asyncio.run(engine.deliver_tickets())
    asyncio.run(engine.deliver_tickets())
    job = reopened.ticket_jobs()[0]
    assert job["status"] == "delivered" and job["attempts"] == 1
    assert reopened.get(incident.id).ticket["mode"] == "mock"
    reopened.close()


def test_failure_requires_review_and_is_not_automatically_replayed(lab, monkeypatch):
    calls = []

    async def ambiguous(incident):
        calls.append(incident.id)
        raise httpx.ReadTimeout("remote body or credential must not be retained")

    monkeypatch.setattr(lab["engine"].itsm, "create", ambiguous)
    incident = detect(lab)
    for _ in range(3):
        asyncio.run(lab["engine"].deliver_tickets())
        lab["api"].post("/api/scan", headers=OP)
    assert calls == [incident["id"]]
    job = jobs(lab, incident)[0]
    assert job["status"] == "needs_review" and job["attempts"] == 1
    assert job["error"] == "ReadTimeout"
    assert "remote body" not in str(job)
    assert incident["ticket_error"] == "ReadTimeout"


def test_retry_requires_explicit_acknowledgement_and_operator(lab, monkeypatch):
    async def fail(incident):
        raise httpx.ConnectTimeout("fixture")

    monkeypatch.setattr(lab["engine"].itsm, "create", fail)
    incident = detect(lab)
    assert retry(lab, incident, acknowledged=False).status_code == 409
    assert retry(lab, incident, headers=AP).status_code == 403
    assert jobs(lab, incident)[0]["attempts"] == 1


def test_acknowledged_retry_completes_and_delivered_job_cannot_repeat(lab, monkeypatch):
    adapter = lab["engine"].itsm
    original = adapter.create

    async def fail(incident):
        raise httpx.ConnectTimeout("fixture")

    monkeypatch.setattr(adapter, "create", fail)
    incident = detect(lab)
    monkeypatch.setattr(adapter, "create", original)
    response = retry(lab, incident)
    assert response.status_code == 200
    assert response.json()[0]["status"] == "delivered"
    assert response.json()[0]["attempts"] == 2
    assert retry(lab, incident).status_code == 409


def test_local_recovery_survives_ticket_failure_and_note_waits_for_create(lab, monkeypatch):
    adapter = lab["engine"].itsm
    original = adapter.create

    async def fail(incident):
        raise httpx.ReadTimeout("fixture")

    monkeypatch.setattr(adapter, "create", fail)
    incident = detect(lab)
    approve(lab, incident)
    result = execute(lab, incident, dry_run=False).json()["incident"]
    assert result["status"] == "resolved" and result["ticket"] is None
    assert [j["status"] for j in jobs(lab, incident)] == ["needs_review", "waiting_for_create"]
    monkeypatch.setattr(adapter, "create", original)
    assert retry(lab, incident).status_code == 200
    asyncio.run(lab["engine"].deliver_tickets())
    assert [j["status"] for j in jobs(lab, incident)] == ["delivered", "delivered"]
    assert lab["engine"].get(incident["id"]).status == "resolved"


def test_interrupted_in_flight_delivery_requires_review_on_restart(lab, tmp_path):
    store = Store(str(tmp_path / "interrupted.db"))
    incident = Incident(status="manual_review", diagnosis="Fixture", evidence=[])
    store.save(
        incident,
        "monitor",
        "incident_detected",
        ticket_operation="create",
        adapter_identity="mock:local",
    )
    job = store.ticket_jobs()[0]
    assert store.claim_ticket(job)
    assert not store.claim_ticket(job)
    engine = Engine(lab["config"], store, lab["gateway"], MockServiceNow())
    asyncio.run(engine.deliver_tickets())
    assert store.ticket_jobs()[0]["status"] == "needs_review"
    assert store.ticket_jobs()[0]["error"] == "DeliveryInterrupted"
    assert store.ticket_jobs()[0]["attempts"] == 1
    store.close()


def test_adapter_identity_change_never_sends_queued_evidence_elsewhere(lab, tmp_path):
    store = Store(str(tmp_path / "identity.db"))
    incident = Incident(status="manual_review", diagnosis="Fixture", evidence=[])
    store.save(
        incident,
        "monitor",
        "incident_detected",
        ticket_operation="create",
        adapter_identity="rest:https://old-sandbox.service-now.com",
    )
    engine = Engine(lab["config"], store, lab["gateway"], MockServiceNow())
    asyncio.run(engine.deliver_tickets())
    job = store.ticket_jobs()[0]
    assert job["status"] == "needs_review" and job["attempts"] == 0
    assert job["error"] == "AdapterIdentityChanged"
    store.close()


def test_duplicate_queue_requests_cannot_create_duplicate_jobs(lab):
    incident = detect(lab)
    stored = lab["engine"].get(incident["id"])
    lab["engine"].store.save(
        stored, "test", "fixture_repeat", ticket_operation="create", adapter_identity="mock:local"
    )
    assert len(jobs(lab, incident)) == 1
    assert jobs(lab, incident)[0]["attempts"] == 1


def test_delivery_metadata_cannot_overwrite_newer_incident_state(lab, tmp_path):
    store = Store(str(tmp_path / "concurrency.db"))
    incident = Incident(status="manual_review", diagnosis="Original", evidence=[])
    store.save(
        incident,
        "monitor",
        "incident_detected",
        ticket_operation="create",
        adapter_identity="mock:local",
    )
    job = store.ticket_jobs()[0]
    store.claim_ticket(job)
    incident.diagnosis = "New evidence arrived while HTTP was in flight"
    store.save(incident, "monitor", "fixture_new_evidence")
    store.finish_ticket(job, result={"mode": "mock", "number": "MOCK", "sys_id": incident.id})
    loaded = store.get(incident.id)
    assert loaded.diagnosis == incident.diagnosis and loaded.ticket["number"] == "MOCK"
    store.close()


def test_cancellation_after_verified_recovery_preserves_resolved_state(lab, monkeypatch):
    incident = detect(lab)
    approve(lab, incident)

    async def interrupted(incident):
        raise asyncio.CancelledError

    monkeypatch.setattr(lab["engine"].itsm, "recovery_note", interrupted)

    async def run():
        with pytest.raises(asyncio.CancelledError):
            await lab["engine"].remediate(
                incident["id"],
                incident["plan"]["id"],
                incident["plan"]["action"],
                False,
                "local-operator",
            )

    asyncio.run(run())
    assert lab["engine"].get(incident["id"]).status == "resolved"
    assert jobs(lab, incident)[-1]["status"] == "needs_review"
    assert jobs(lab, incident)[-1]["error"] == "DeliveryInterrupted"
    lab["engine"].store.recover_ticket_deliveries()
    assert jobs(lab, incident)[-1]["status"] == "needs_review"
    assert lab["engine"].get(incident["id"]).status == "resolved"


def test_ticket_state_metrics_use_gauges(lab, monkeypatch):
    async def fail(incident):
        raise httpx.ConnectTimeout("fixture")

    monkeypatch.setattr(lab["engine"].itsm, "create", fail)
    detect(lab)
    metrics = lab["api"].get("/metrics").text
    assert "# TYPE nexus_ticket_jobs_needs_review gauge" in metrics
    assert "nexus_ticket_jobs_needs_review 1" in metrics


def test_post_recovery_delivery_error_does_not_reclassify_verified_service(lab, monkeypatch):
    incident = detect(lab)
    approve(lab, incident)

    async def broken_delivery(incident, recovered=False):
        raise RuntimeError("fixture delivery subsystem error")

    monkeypatch.setattr(lab["engine"], "sync_ticket", broken_delivery)
    result = execute(lab, incident, dry_run=False).json()["incident"]
    assert result["status"] == "resolved" and result["resolved_at"] is not None
    assert jobs(lab, incident)[-1]["status"] == "pending"
    assert (
        lab["api"].get(f"/api/incidents/{incident['id']}/verification", headers=OP).json()["valid"]
    )


def test_pending_delivery_is_drained_automatically_after_app_restart(lab, tmp_path):
    path = str(tmp_path / "automatic.db")
    store = Store(path)
    incident = Incident(
        status="manual_review", diagnosis="Fixture queued before restart", evidence=[]
    )
    store.save(
        incident,
        "monitor",
        "incident_detected",
        ticket_operation="create",
        adapter_identity="mock:local",
    )
    store.close()
    config = replace(lab["config"], db_path=path, monitor_enabled=True, poll_seconds=5)
    application = create_app(config, lab["gateway"], MockServiceNow())
    with TestClient(application) as client:
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            states = client.get(f"/api/incidents/{incident.id}/tickets", headers=OP).json()
            if states[0]["status"] == "delivered":
                break
            time.sleep(0.01)
        assert states[0]["status"] == "delivered" and states[0]["attempts"] == 1


def test_manual_flush_cannot_replay_review_jobs(lab, monkeypatch):
    async def fail(incident):
        raise httpx.ReadTimeout("fixture")

    monkeypatch.setattr(lab["engine"].itsm, "create", fail)
    incident = detect(lab)
    assert lab["api"].post("/api/tickets/flush", headers=AP).status_code == 403
    assert lab["api"].post("/api/tickets/flush", headers=OP).status_code == 200
    assert jobs(lab, incident)[0]["attempts"] == 1


def test_recovery_note_cannot_be_redirected_to_a_different_ticket_origin(lab, tmp_path):
    store = Store(str(tmp_path / "note-origin.db"))
    incident = Incident(status="resolved", diagnosis="Fixture", evidence=[])
    store.save(
        incident,
        "monitor",
        "fixture",
        ticket_operation="create",
        adapter_identity="rest:https://old-sandbox.service-now.com",
    )
    create = store.ticket_jobs()[0]
    store.claim_ticket(create)
    store.finish_ticket(create, result={"mode": "mock", "number": "MOCK", "sys_id": incident.id})
    incident = store.get(incident.id)
    store.save(
        incident,
        "verifier",
        "fixture",
        ticket_operation="recovery_note",
        adapter_identity="mock:local",
    )
    engine = Engine(lab["config"], store, lab["gateway"], MockServiceNow())
    asyncio.run(engine.deliver_tickets())
    assert store.ticket_jobs()[-1]["error"] == "TicketOriginChanged"
    assert store.ticket_jobs()[-1]["attempts"] == 0
    store.close()


def test_legacy_rest_ticket_without_recorded_origin_is_not_patched(lab, tmp_path):
    class RestFixture:
        mode = "rest"
        identity = "rest:https://dev-fixture.service-now.com"
        calls = 0

        async def recovery_note(self, incident):
            self.calls += 1

    adapter = RestFixture()
    store = Store(str(tmp_path / "legacy-origin.db"))
    incident = Incident(
        status="resolved",
        diagnosis="Legacy fixture",
        evidence=[],
        ticket={"mode": "rest", "sys_id": "a" * 32, "number": "INC-FIXTURE"},
    )
    store.save(
        incident,
        "verifier",
        "fixture",
        ticket_operation="recovery_note",
        adapter_identity=adapter.identity,
    )
    engine = Engine(lab["config"], store, lab["gateway"], adapter)
    asyncio.run(engine.deliver_tickets())
    assert store.ticket_jobs()[0]["error"] == "LegacyTicketOriginUnknown"
    assert adapter.calls == 0
    store.close()


def test_cancelled_create_enters_review_without_waiting_for_process_restart(lab, tmp_path):
    class CancelledAdapter(MockServiceNow):
        async def create(self, incident):
            raise asyncio.CancelledError

    store = Store(str(tmp_path / "cancelled-create.db"))
    incident = Incident(status="manual_review", diagnosis="Fixture", evidence=[])
    store.save(
        incident,
        "monitor",
        "incident_detected",
        ticket_operation="create",
        adapter_identity="mock:local",
    )
    engine = Engine(lab["config"], store, lab["gateway"], CancelledAdapter())
    with pytest.raises(asyncio.CancelledError):
        asyncio.run(engine.deliver_tickets())
    asyncio.run(engine.deliver_tickets())
    job = store.ticket_jobs()[0]
    assert job["status"] == "needs_review" and job["error"] == "DeliveryInterrupted"
    assert job["attempts"] == 1
    store.close()
