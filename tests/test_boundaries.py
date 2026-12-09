import asyncio
from dataclasses import replace

import httpx
import pytest

from nexus.config import local_demo_url
from nexus.demo_client import DemoClient
from nexus.engine import Engine
from nexus.itsm import MockServiceNow, ServiceNowREST
from nexus.models import Incident, Plan
from nexus.store import Store
from tests.conftest import DEMO, DM, OP, approve, detect, execute


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com",
        "http://10.0.0.1",
        "http://localhost@evil.test",
        "http://127.0.0.1/path",
        "http://demo?redirect=1",
    ],
)
def test_target_url_boundary(url):
    with pytest.raises(ValueError):
        local_demo_url(url)


def test_tokens_must_be_distinct(lab):
    with pytest.raises(ValueError):
        replace(lab["config"], approver_token=lab["config"].operator_token)


def test_audit_and_incident_persist_after_reopening(tmp_path):
    path = str(tmp_path / "nexus.db")
    store = Store(path)
    incident = Incident(status="manual_review", diagnosis="Unknown", evidence=[])
    store.save(incident, "monitor", "incident_detected")
    store.close()
    reopened = Store(path)
    assert reopened.get(incident.id) == incident
    assert reopened.audit()[0]["event"] == "incident_detected"
    reopened.close()


def test_restart_marks_interrupted_execution_failed(tmp_path, lab):
    store = Store(str(tmp_path / "restart.db"))
    incident = Incident(
        status="remediating",
        diagnosis="Synthetic",
        evidence=[],
        plan=Plan(fault_id="test-fault", boot_id="test-boot"),
    )
    store.save(incident, "local-operator", "remediation_started")
    Engine(lab["config"], store, lab["gateway"], MockServiceNow())
    assert store.get(incident.id).status == "failed"
    assert store.audit()[-1]["event"] == "execution_interrupted"
    store.close()


def test_demo_rejects_changed_instance_and_duplicate_restore(lab):
    incident = detect(lab)
    plan = incident["plan"]
    wrong = {"fault_id": plan["fault_id"], "boot_id": "other-instance"}
    assert lab["demo"].post("/admin/restore-memory", headers=DM, json=wrong).status_code == 409
    correct = {"fault_id": plan["fault_id"], "boot_id": plan["boot_id"]}
    assert lab["demo"].post("/admin/restore-memory", headers=DM, json=correct).status_code == 200
    assert lab["demo"].post("/admin/restore-memory", headers=DM, json=correct).status_code == 409


def test_changed_instance_invalidates_existing_approval(lab):
    incident = detect(lab)
    approve(lab, incident)
    lab["demo"].app.state.boot_id = "new-boot"
    assert execute(lab, incident, dry_run=False).status_code == 409


def test_malformed_telemetry_fails_closed():
    async def handler(request):
        if request.url.path == "/telemetry":
            return httpx.Response(200, json={"memory_percent": 99})
        return httpx.Response(503)

    async def run():
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(handler),
            base_url="http://demo",
        ) as client:
            return await DemoClient(client, DEMO).observe()

    observation = asyncio.run(run())
    assert not observation.healthy and not observation.known_fault
    assert "telemetry:ValidationError" in observation.errors


@pytest.mark.parametrize(
    "url,ack",
    [
        ("https://dev123.service-now.com", ""),
        ("http://dev123.service-now.com", "sandbox-only"),
        ("https://evil.test", "sandbox-only"),
        ("https://dev123.service-now.com@evil.test", "sandbox-only"),
    ],
)
def test_servicenow_requires_explicit_sandbox_configuration(url, ack):
    with pytest.raises(ValueError):
        ServiceNowREST(url, "test-token", ack)


def test_servicenow_rest_contract_uses_mock_transport():
    calls = []

    async def handler(request):
        calls.append(request)
        return httpx.Response(
            201 if request.method == "POST" else 200,
            json={
                "result": {"sys_id": "a" * 32, "number": "INC-TEST"},
            },
        )

    async def run():
        adapter = ServiceNowREST("https://dev123.service-now.com", "token", "sandbox-only")
        await adapter.client.aclose()
        adapter.client = httpx.AsyncClient(
            base_url="https://dev123.service-now.com",
            transport=httpx.MockTransport(handler),
            headers={"Authorization": "Bearer token"},
        )
        incident = Incident(status="manual_review", diagnosis="Unknown", evidence=[])
        incident.ticket = await adapter.create(incident)
        await adapter.recovery_note(incident)
        await adapter.close()
        return incident

    incident = asyncio.run(run())
    assert incident.ticket["number"] == "INC-TEST"
    assert [r.method for r in calls] == ["POST", "PATCH"]
    assert calls[0].url.path == "/api/now/table/incident"
    assert calls[1].url.path.endswith("a" * 32)
    assert b"correlation_id" in calls[0].content
    assert b"work_notes" in calls[1].content


def test_unknown_incident_returns_404(lab):
    assert lab["api"].get("/api/incidents/missing", headers=OP).status_code == 404
