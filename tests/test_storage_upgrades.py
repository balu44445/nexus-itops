import sqlite3

import pytest

from nexus import migrations
from nexus.migrations import CURRENT_VERSION, SchemaError
from nexus.models import Incident
from nexus.store import Store


def legacy_database(path):
    """Historical core schema before the durable delivery queue existed."""
    db = sqlite3.connect(path)
    db.executescript("""
        CREATE TABLE incidents (
            id TEXT PRIMARY KEY, service TEXT NOT NULL, status TEXT NOT NULL,
            document TEXT NOT NULL
        );
        CREATE TABLE audit (
            seq INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL,
            incident_id TEXT, actor TEXT NOT NULL, event TEXT NOT NULL, detail TEXT NOT NULL
        );
    """)
    incident = Incident(status="manual_review", diagnosis="Historical evidence", evidence=[])
    db.execute(
        "INSERT INTO incidents VALUES (?,?,?,?)",
        (incident.id, incident.service, incident.status, incident.model_dump_json()),
    )
    db.execute(
        "INSERT INTO audit VALUES (7,?,?,?,?,?)",
        (incident.created_at, incident.id, "monitor", "incident_detected", '{"legacy":true}'),
    )
    db.commit()
    db.close()
    return incident


def test_unversioned_core_upgrade_preserves_records_without_replaying_tickets(tmp_path):
    path = tmp_path / "legacy.db"
    incident = legacy_database(path)
    store = Store(str(path))
    try:
        assert store.schema_version == CURRENT_VERSION
        assert store.get(incident.id) == incident
        assert store.audit() == [
            {
                "seq": 7,
                "at": incident.created_at,
                "incident_id": incident.id,
                "actor": "monitor",
                "event": "incident_detected",
                "detail": {"legacy": True},
            }
        ]
        assert store.ticket_jobs() == []
        assert store.db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    finally:
        store.close()


def test_unversioned_delivery_upgrade_preserves_uncertain_job_and_attempts(tmp_path):
    path = str(tmp_path / "legacy-delivery.db")
    store = Store(path)
    incident = Incident(status="manual_review", diagnosis="Queue fixture", evidence=[])
    store.save(
        incident,
        "monitor",
        "incident_detected",
        ticket_operation="create",
        adapter_identity="mock:local",
    )
    assert store.claim_ticket(store.ticket_jobs()[0])
    jobs, events = store.ticket_jobs(), store.audit()
    store.db.execute("DROP INDEX audit_incident_sequence_index")
    # Reconstruct the historical layout, which never had an identity-session table.
    store.db.execute("DROP TABLE auth_sessions")
    store.db.execute("PRAGMA user_version=0")
    store.db.commit()
    store.close()
    upgraded = Store(path)
    try:
        # Startup interruption recovery belongs to Engine, after ownership is acquired.
        assert upgraded.ticket_jobs() == jobs
        assert upgraded.audit() == events
        assert upgraded.ticket_jobs()[0]["attempts"] == 1
        assert upgraded.ticket_jobs()[0]["status"] == "in_flight"
    finally:
        upgraded.close()


def test_version_one_upgrade_and_reopen_are_idempotent(tmp_path):
    path = tmp_path / "versioned.db"
    incident = legacy_database(path)
    db = sqlite3.connect(path)
    for statement in migrations.MIGRATIONS[1]:
        db.execute(statement)
    db.execute("PRAGMA user_version=1")
    db.commit()
    db.close()
    for _ in range(2):
        store = Store(str(path))
        try:
            assert store.schema_version == CURRENT_VERSION
            assert store.get(incident.id) == incident
            assert len(store.audit()) == 1
            plan = store.db.execute(
                "EXPLAIN QUERY PLAN SELECT * FROM audit WHERE incident_id=? ORDER BY seq LIMIT 200",
                (incident.id,),
            ).fetchall()
            assert any("audit_incident_sequence_index" in row[3] for row in plan)
        finally:
            store.close()


def test_failed_upgrade_rolls_back_all_schema_steps_and_version(tmp_path, monkeypatch):
    path = tmp_path / "rollback.db"
    legacy_database(path)
    with sqlite3.connect(path) as db:
        before = list(db.iterdump())
    monkeypatch.setitem(
        migrations.MIGRATIONS,
        2,
        (
            "CREATE TABLE must_rollback (id INTEGER)",
            "THIS IS NOT VALID SQL",
        ),
    )
    with pytest.raises(sqlite3.OperationalError):
        Store(str(path))
    with sqlite3.connect(path) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 0
        assert list(db.iterdump()) == before


def test_future_schema_is_refused_without_touching_database(tmp_path):
    path = tmp_path / "future.db"
    with sqlite3.connect(path) as db:
        db.execute(f"PRAGMA user_version={CURRENT_VERSION + 1}")
        db.execute("CREATE TABLE future_records (value TEXT)")
        db.execute("INSERT INTO future_records VALUES ('retain me')")
    before = path.read_bytes()
    with pytest.raises(SchemaError, match="newer"):
        Store(str(path))
    assert path.read_bytes() == before
    assert not path.with_name(path.name + "-wal").exists()


@pytest.mark.parametrize(
    "schema",
    [
        "CREATE TABLE unrelated (id TEXT)",
        "CREATE TABLE incidents (wrong_column TEXT); CREATE TABLE audit (seq INTEGER)",
    ],
)
def test_unknown_legacy_schema_is_refused_without_repair_or_data_loss(tmp_path, schema):
    path = tmp_path / "unknown.db"
    with sqlite3.connect(path) as db:
        db.executescript(schema)
    before = path.read_bytes()
    with pytest.raises(SchemaError):
        Store(str(path))
    assert path.read_bytes() == before


def test_in_memory_store_is_versioned_too():
    store = Store(":memory:")
    try:
        assert store.db.execute("PRAGMA user_version").fetchone()[0] == CURRENT_VERSION
    finally:
        store.close()


def test_matching_column_names_with_wrong_types_are_not_adopted(tmp_path):
    path = tmp_path / "wrong-type.db"
    legacy_database(path)
    with sqlite3.connect(path) as db:
        db.execute("ALTER TABLE incidents RENAME TO old_incidents")
        db.execute(
            "CREATE TABLE incidents (id TEXT PRIMARY KEY, service TEXT NOT NULL, "
            "status TEXT NOT NULL, document INTEGER NOT NULL)"
        )
        db.execute("DROP TABLE old_incidents")
    before = path.read_bytes()
    with pytest.raises(SchemaError, match="constraints"):
        Store(str(path))
    assert path.read_bytes() == before


def test_missing_tables_in_a_versioned_database_are_not_silently_recreated(tmp_path):
    path = tmp_path / "missing.db"
    with sqlite3.connect(path) as db:
        db.execute(f"PRAGMA user_version={CURRENT_VERSION}")
    with pytest.raises(SchemaError, match="Unrecognized"):
        Store(str(path))


def test_version_two_upgrade_preserves_history_and_advances_execution_contract(tmp_path):
    path = tmp_path / "version-two.db"
    incident = legacy_database(path)
    with sqlite3.connect(path) as db:
        for version in [1, 2]:
            for statement in migrations.MIGRATIONS[version]:
                db.execute(statement)
        db.execute("PRAGMA user_version=2")
    store = Store(str(path))
    try:
        assert store.schema_version == CURRENT_VERSION
        assert store.get(incident.id) == incident
        assert len(store.audit()) == 1
        assert store.execution_control()["revision"] == 0
    finally:
        store.close()


def test_execution_control_database_is_refused_by_old_schema_contract(tmp_path, monkeypatch):
    path = tmp_path / "paused.db"
    store = Store(str(path))
    store.set_execution_control(True, 0, "Keep recovery paused across restarts", "local-operator")
    store.close()
    before = path.read_bytes()
    monkeypatch.setattr(migrations, "CURRENT_VERSION", 2)
    with pytest.raises(SchemaError, match="newer"):
        Store(str(path))
    assert path.read_bytes() == before


def test_identity_database_refuses_v3_controller_and_removed_version_marker(tmp_path, monkeypatch):
    path = tmp_path / "identity.db"
    Store(str(path)).close()
    before = path.read_bytes()
    with monkeypatch.context() as patch:
        patch.setattr(migrations, "CURRENT_VERSION", 3)
        with pytest.raises(SchemaError, match="newer"):
            Store(str(path))
    assert path.read_bytes() == before
    with sqlite3.connect(path) as db:
        db.execute("PRAGMA user_version=0")
    with pytest.raises(SchemaError, match="Unrecognized"):
        Store(str(path))
