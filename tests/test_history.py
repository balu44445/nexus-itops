import pytest

from nexus.models import Incident
from tests.conftest import OP, approve, detect, execute


def test_incident_pages_are_ordered_without_duplicates_or_omissions(lab):
    store = lab["engine"].store
    inserted = []
    for index in range(5):
        incident = Incident(status="resolved", diagnosis=f"Fixture {index}", evidence=[])
        store.save(incident, "test", "fixture_history")
        inserted.append(incident.id)
    pages = [
        lab["api"].get("/api/incidents", headers=OP, params={"limit": 2, "offset": n}).json()
        for n in [0, 2, 4]
    ]
    ids = [i["id"] for page in pages for i in page]
    assert ids == list(reversed(inserted))
    assert lab["api"].get("/api/incidents", headers=OP, params={"offset": 10}).json() == []


def test_audit_pages_and_filters_preserve_sequence(lab):
    first = detect(lab)
    approve(lab, first)
    execute(lab, first, dry_run=False)
    second = detect(lab, "dependency-outage")
    all_events = lab["engine"].store.audit(first["id"])
    pages = []
    for offset in range(0, len(all_events), 2):
        response = lab["api"].get(
            "/api/audit",
            headers=OP,
            params={
                "incident_id": first["id"],
                "limit": 2,
                "offset": offset,
            },
        )
        pages.extend(response.json())
    assert pages == all_events
    assert all(e["incident_id"] != second["id"] for e in pages)
    trace = lab["api"].get(f"/api/incidents/{first['id']}/trace", headers=OP).json()
    assert trace["events"] == all_events


@pytest.mark.parametrize(
    "path,params",
    [
        ("/api/incidents", {"limit": 0}),
        ("/api/incidents", {"limit": 501}),
        ("/api/audit", {"offset": -1}),
        ("/api/audit", {"limit": 1000}),
        ("/api/audit", {"offset": 2**63}),
    ],
)
def test_pagination_bounds_are_validated(lab, path, params):
    assert lab["api"].get(path, headers=OP, params=params).status_code == 422


def test_metrics_are_complete_even_when_history_is_paged(lab):
    for _ in range(2):
        incident = detect(lab)
        execute(lab, incident, dry_run=False)  # Intentionally denied.
        approve(lab, incident)
        execute(lab, incident, dry_run=False)
    assert len(lab["api"].get("/api/incidents", headers=OP, params={"limit": 1}).json()) == 1
    assert lab["engine"].store.metrics() == {
        "nexus_incidents_total": 2,
        "nexus_recoveries_verified_total": 2,
        "nexus_remediations_started_total": 2,
        "nexus_policy_denials_total": 2,
    }


def test_metrics_do_not_deserialize_incident_or_audit_history(lab, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("Metrics must use aggregate SQL, not load history")

    monkeypatch.setattr(lab["engine"].store, "list", forbidden)
    monkeypatch.setattr(lab["engine"].store, "audit", forbidden)
    assert "nexus_incidents_total 0" in lab["api"].get("/metrics").text
