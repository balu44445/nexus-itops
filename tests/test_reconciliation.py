import asyncio
import sqlite3
from uuid import uuid4

import httpx
import pytest

from nexus.engine import PolicyError
from nexus.itsm import MockAcknowledgementLost, MockServiceNow, ServiceNowREST
from nexus.models import TicketLookup, TicketMatch
from tests.conftest import AP, OP, approve, detect, execute


def lost_ack(lab):
    lab["engine"].itsm.lose_ack_creates = 1
    incident = detect(lab)
    assert incident["ticket_error"] == "MockAcknowledgementLost"
    assert len(lab["engine"].itsm.records) == 1
    return incident


def reconcile(lab, incident, body=None, headers=None):
    return lab["api"].post(
        f"/api/incidents/{incident['id']}/tickets/reconcile", json=body or {}, headers=headers or OP
    )


def reviewed_retry(lab, incident):
    return lab["api"].post(
        f"/api/incidents/{incident['id']}/tickets/retry",
        headers=OP,
        json={"operation": "create", "acknowledge_possible_duplicate": True},
    )


def test_preview_then_attach_existing_ticket_without_new_create(lab):
    incident = lost_ack(lab)
    preview = reconcile(lab, incident).json()
    assert preview["dry_run"] and not preview["attached"]
    candidate = preview["candidate"]
    assert candidate["correlation_id"] == incident["id"]
    assert lab["engine"].get(incident["id"]).ticket is None
    attached = reconcile(
        lab, incident, {"dry_run": False, "expected_sys_id": candidate["sys_id"]}
    ).json()
    assert attached["attached"] and attached["ticket"]["reconciled"]
    assert attached["jobs"][0]["status"] == "delivered"
    assert attached["jobs"][0]["attempts"] == 1
    assert len(lab["engine"].itsm.records) == 1
    events = lab["engine"].store.audit(incident["id"])
    assert any(e["event"] == "ticket_reconciled" and e["actor"] == "local-operator" for e in events)
    assert not any(e["event"] == "ticket_created" for e in events)


def test_existing_match_blocks_even_acknowledged_create_retry(lab):
    incident = lost_ack(lab)
    assert reviewed_retry(lab, incident).status_code == 409
    assert len(lab["engine"].itsm.records) == 1
    assert lab["engine"].store.ticket_jobs(incident["id"])[0]["attempts"] == 1


def test_attach_unblocks_waiting_note_and_preserves_recovery(lab):
    incident = lost_ack(lab)
    approve(lab, incident)
    assert execute(lab, incident, dry_run=False).json()["incident"]["status"] == "resolved"
    assert lab["engine"].store.ticket_jobs(incident["id"])[1]["status"] == "waiting_for_create"
    candidate = reconcile(lab, incident).json()["candidate"]
    reconcile(lab, incident, {"dry_run": False, "expected_sys_id": candidate["sys_id"]})
    lab["api"].post("/api/tickets/flush", headers=OP)
    assert [j["status"] for j in lab["engine"].store.ticket_jobs(incident["id"])] == [
        "delivered"
    ] * 2
    assert [j["attempts"] for j in lab["engine"].store.ticket_jobs(incident["id"])] == [1, 1]
    assert lab["engine"].get(incident["id"]).status == "resolved"


def test_missing_match_stays_in_review_and_never_creates_during_lookup(lab):
    lab["engine"].itsm.fail_creates = 1
    incident = detect(lab)
    result = reconcile(lab, incident, {"dry_run": False, "expected_sys_id": "a" * 32}).json()
    assert not result["attached"] and result["reason"] == "no_visible_match"
    assert lab["engine"].itsm.records == []
    assert lab["engine"].store.ticket_jobs(incident["id"])[0]["status"] == "needs_review"


def test_multiple_matches_stay_in_review(lab):
    incident = lost_ack(lab)
    lab["engine"].itsm.records.append(
        TicketMatch(
            mode="mock", sys_id=uuid4().hex, number="MOCK-SECOND", correlation_id=incident["id"]
        )
    )
    response = reconcile(lab, incident).json()
    assert not response["attached"] and response["reason"] == "ambiguous_or_incomplete_lookup"
    assert reviewed_retry(lab, incident).status_code == 409
    assert len(lab["engine"].itsm.records) == 2


@pytest.mark.parametrize("count,more", [(2, False), (0, False), (1, True)])
def test_incomplete_lookup_metadata_cannot_be_treated_as_unique(lab, monkeypatch, count, more):
    incident = lost_ack(lab)
    record = lab["engine"].itsm.records[0]

    async def incomplete(incident_id):
        return TicketLookup(matches=[record], total_count=count, has_more=more)

    monkeypatch.setattr(lab["engine"].itsm, "lookup", incomplete)
    assert reconcile(lab, incident).json()["reason"] == "ambiguous_or_incomplete_lookup"
    assert reviewed_retry(lab, incident).status_code == 409


def test_lookup_failure_keeps_review_and_redacts_remote_errors(lab, monkeypatch):
    incident = lost_ack(lab)

    async def failed(incident_id):
        raise httpx.ReadTimeout("sensitive response or credential")

    monkeypatch.setattr(lab["engine"].itsm, "lookup", failed)
    assert reconcile(lab, incident).status_code == 502
    assert reviewed_retry(lab, incident).status_code == 502
    events = lab["api"].get("/api/audit", headers=OP).text
    assert "ReadTimeout" in events and "sensitive response" not in events
    assert lab["engine"].store.ticket_jobs(incident["id"])[0]["attempts"] == 1


@pytest.mark.parametrize("mode,correlation", [("rest", None), ("mock", "different")])
def test_adapter_cannot_return_a_different_mode_or_correlation(lab, monkeypatch, mode, correlation):
    incident = lost_ack(lab)

    async def mismatched(incident_id):
        return TicketLookup(
            matches=[
                TicketMatch(
                    mode=mode,
                    sys_id=uuid4().hex,
                    number="FIXTURE",
                    correlation_id=incident_id if correlation is None else str(uuid4()),
                )
            ],
            total_count=1,
        )

    monkeypatch.setattr(lab["engine"].itsm, "lookup", mismatched)
    assert reconcile(lab, incident).status_code == 502
    assert lab["engine"].get(incident["id"]).ticket is None


def test_reconciliation_requires_operator_and_explicit_expected_match(lab):
    incident = lost_ack(lab)
    assert reconcile(lab, incident, headers=AP).status_code == 403
    assert reconcile(lab, incident, {"dry_run": False}).status_code == 409
    assert (
        reconcile(lab, incident, {"dry_run": False, "expected_sys_id": "a" * 32}).status_code == 409
    )
    assert (
        lab["api"].post(f"/api/incidents/{incident['id']}/tickets/reconcile", json={}).status_code
        == 401
    )


def test_changed_adapter_is_blocked_before_lookup(lab, monkeypatch):
    incident = lost_ack(lab)
    monkeypatch.setattr(lab["engine"].itsm, "identity", "mock:another-instance")

    async def forbidden(incident_id):
        raise AssertionError("Must not look up on another adapter")

    monkeypatch.setattr(lab["engine"].itsm, "lookup", forbidden)
    assert reconcile(lab, incident).status_code == 409


def test_stale_preview_and_delivered_job_cannot_be_attached(lab):
    incident = lost_ack(lab)
    candidate = reconcile(lab, incident).json()["candidate"]
    replacement = TicketMatch(
        mode="mock", sys_id=uuid4().hex, number="NEW", correlation_id=incident["id"]
    )
    lab["engine"].itsm.records[:] = [replacement]
    assert (
        reconcile(
            lab, incident, {"dry_run": False, "expected_sys_id": candidate["sys_id"]}
        ).status_code
        == 409
    )
    assert reconcile(
        lab, incident, {"dry_run": False, "expected_sys_id": replacement.sys_id}
    ).json()["attached"]
    assert reconcile(lab, incident).status_code == 409


def test_concurrent_attach_only_succeeds_once(lab):
    incident = lost_ack(lab)
    expected = reconcile(lab, incident).json()["candidate"]["sys_id"]

    async def race():
        args = (incident["id"], False, expected, "local-operator")
        return await asyncio.gather(
            lab["engine"].reconcile_ticket(*args),
            lab["engine"].reconcile_ticket(*args),
            return_exceptions=True,
        )

    results = asyncio.run(race())
    assert sum(isinstance(r, dict) and r["attached"] for r in results) == 1
    assert sum(isinstance(r, PolicyError) for r in results) == 1


def test_attach_and_waiting_note_activation_are_atomic(lab):
    incident = lost_ack(lab)
    approve(lab, incident)
    execute(lab, incident, dry_run=False)
    store = lab["engine"].store
    store.db.execute(
        "CREATE TRIGGER block_note BEFORE UPDATE OF status ON ticket_jobs "
        "WHEN NEW.operation='recovery_note' AND NEW.status='pending' "
        "BEGIN SELECT RAISE(ABORT, 'fixture'); END"
    )
    create = store.ticket_jobs(incident["id"])[0]
    ticket = lab["engine"].itsm.records[0].model_dump()
    with pytest.raises(sqlite3.IntegrityError):
        store.reconcile_ticket(create, ticket, "local-operator")
    assert store.ticket_jobs(incident["id"])[0]["status"] == "needs_review"
    assert not any(e["event"] == "ticket_reconciled" for e in store.audit(incident["id"]))


def test_mock_record_survives_controller_adapter_reopen(tmp_path):
    from nexus.models import Incident

    path = str(tmp_path / "mock-remote.db")
    incident = Incident(status="manual_review", diagnosis="Fixture", evidence=[])
    first = MockServiceNow(lose_ack_creates=1, records_path=path)
    with pytest.raises(MockAcknowledgementLost):
        asyncio.run(first.create(incident))
    asyncio.run(first.close())
    second = MockServiceNow(records_path=path)
    lookup = asyncio.run(second.lookup(incident.id))
    assert lookup.total_count == 1 and lookup.unique_match.correlation_id == incident.id
    asyncio.run(second.close())


def rest_lookup_response(records, headers=None, incident_id=None):
    calls = []

    async def run():
        adapter = ServiceNowREST("https://dev-fixture.service-now.com", "fixture", "sandbox-only")
        await adapter.client.aclose()

        def handler(request):
            calls.append(request)
            return httpx.Response(200, json={"result": records}, headers=headers or {})

        adapter.client = httpx.AsyncClient(
            base_url="https://dev-fixture.service-now.com",
            transport=httpx.MockTransport(handler),
            trust_env=False,
            follow_redirects=False,
        )
        try:
            return await adapter.lookup(incident_id)
        finally:
            await adapter.close()

    return run, calls


def test_rest_lookup_uses_bounded_read_only_correlation_query():
    incident_id = str(uuid4())
    run, calls = rest_lookup_response(
        [{"sys_id": "a" * 32, "number": "INC-FIXTURE", "correlation_id": incident_id}],
        {"X-Total-Count": "1"},
        incident_id,
    )
    result = asyncio.run(run())
    assert result.unique_match.sys_id == "a" * 32
    assert len(calls) == 1 and calls[0].method == "GET"
    assert calls[0].url.params["sysparm_query"] == f"correlation_id={incident_id}"
    assert calls[0].url.params["sysparm_limit"] == "2"
    assert calls[0].url.params["sysparm_fields"] == "sys_id,number,correlation_id"


@pytest.mark.parametrize(
    "header", [{"X-Total-Count": "2"}, {"Link": '<https://untrusted.invalid/page>; rel="next"'}]
)
def test_rest_pagination_or_counts_prevent_false_unique_result(header):
    incident_id = str(uuid4())
    run, calls = rest_lookup_response(
        [{"sys_id": "b" * 32, "number": "INC-FIXTURE", "correlation_id": incident_id}],
        header,
        incident_id,
    )
    assert asyncio.run(run()).unique_match is None
    assert len(calls) == 1


@pytest.mark.parametrize("header", ["-1", "unknown"])
def test_rest_rejects_invalid_count_header(header):
    run, _ = rest_lookup_response([], {"X-Total-Count": header}, str(uuid4()))
    with pytest.raises(ValueError):
        asyncio.run(run())


def test_rest_rejects_query_injection_before_any_http_call():
    run, calls = rest_lookup_response([], incident_id="id^ORactive=true")
    with pytest.raises(ValueError):
        asyncio.run(run())
    assert calls == []


def test_rest_rejects_an_ignored_correlation_filter():
    run, _ = rest_lookup_response(
        [{"sys_id": "a" * 32, "number": "INC-WRONG", "correlation_id": str(uuid4())}],
        incident_id=str(uuid4()),
    )
    with pytest.raises(ValueError):
        asyncio.run(run())
