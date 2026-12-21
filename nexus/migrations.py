"""Ordered, transactional upgrades for the local controller database."""

import sqlite3

CURRENT_VERSION = 4


class SchemaError(RuntimeError):
    pass


TABLE_COLUMNS = {
    "incidents": ("id", "service", "status", "document"),
    "audit": ("seq", "at", "incident_id", "actor", "event", "detail"),
    "ticket_jobs": (
        "id",
        "incident_id",
        "operation",
        "adapter_identity",
        "status",
        "attempts",
        "created_at",
        "updated_at",
        "payload",
        "result",
        "error",
    ),
}
LEGACY_TABLES = set(TABLE_COLUMNS)
TABLE_COLUMNS["auth_sessions"] = (
    "id",
    "issuer",
    "subject",
    "role",
    "binding",
    "csrf",
    "expires_at",
    "created_at",
)

# Version 1 adopts the schema used by the unversioned v0.1–v0.5 releases. Existing
# incidents/events are never rewritten and missing historical jobs are not invented.
MIGRATIONS = {
    1: (
        "CREATE TABLE IF NOT EXISTS incidents (id TEXT PRIMARY KEY, service TEXT NOT NULL, "
        "status TEXT NOT NULL, document TEXT NOT NULL)",
        "CREATE UNIQUE INDEX IF NOT EXISTS one_active_incident ON incidents(service) "
        "WHERE status != 'resolved'",
        "CREATE TABLE IF NOT EXISTS audit (seq INTEGER PRIMARY KEY AUTOINCREMENT, "
        "at TEXT NOT NULL, incident_id TEXT, actor TEXT NOT NULL, event TEXT NOT NULL, "
        "detail TEXT NOT NULL)",
        "CREATE INDEX IF NOT EXISTS audit_event_index ON audit(event)",
        "CREATE TABLE IF NOT EXISTS ticket_jobs (id TEXT PRIMARY KEY, incident_id TEXT NOT NULL, "
        "operation TEXT NOT NULL, adapter_identity TEXT NOT NULL, status TEXT NOT NULL, "
        "attempts INTEGER NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL, "
        "payload TEXT NOT NULL, result TEXT, error TEXT, UNIQUE(incident_id, operation))",
        "CREATE INDEX IF NOT EXISTS ticket_job_status_index ON ticket_jobs(status)",
    ),
    2: ("CREATE INDEX audit_incident_sequence_index ON audit(incident_id, seq)",),
    # Control state lives in audit. Advance the contract so older binaries that ignore
    # execution pauses refuse this database rather than silently bypassing the gate.
    3: (),
    # Older binaries must refuse identity-bound sessions and approval records.
    4: (
        "CREATE TABLE auth_sessions (id TEXT PRIMARY KEY, issuer TEXT NOT NULL, "
        "subject TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN ('operator','approver')), "
        "binding TEXT NOT NULL, csrf TEXT NOT NULL, expires_at INTEGER NOT NULL, "
        "created_at TEXT NOT NULL)",
        "CREATE INDEX auth_session_expiry ON auth_sessions(expires_at)",
    ),
}


def validate_layout(db: sqlite3.Connection, version: int):
    tables = {
        row[0]
        for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")
        if not row[0].startswith("sqlite_")
    }
    # The earliest unversioned releases did not have a delivery queue.
    legacy_layouts = (set(), {"incidents", "audit"}, LEGACY_TABLES)
    expected = set(TABLE_COLUMNS) if version >= 4 else LEGACY_TABLES
    if (version == 0 and tables not in legacy_layouts) or (version > 0 and tables != expected):
        raise SchemaError("Unrecognized database layout; leave the file unchanged and review it")
    for table in tables:
        # Table names come only from the fixed allowlist above.
        fields = list(db.execute(f"PRAGMA table_info({table})"))
        columns = tuple(row[1] for row in fields)
        if columns != TABLE_COLUMNS[table]:
            raise SchemaError(f"Incompatible {table} schema; automatic upgrade refused")
        nullable = {"id", "seq", "incident_id"} if table == "audit" else {"id"}
        if table == "ticket_jobs":
            nullable.update({"result", "error"})
        for field in fields:
            column = field[1]
            expected_type = "INTEGER" if column in {"seq", "attempts", "expires_at"} else "TEXT"
            expected_key = 1 if column == ("seq" if table == "audit" else "id") else 0
            if (
                field[2].upper() != expected_type
                or field[5] != expected_key
                or (column not in nullable and not field[3])
            ):
                raise SchemaError(f"Incompatible {table} constraints; automatic upgrade refused")


def migrate(db: sqlite3.Connection) -> int:
    version = db.execute("PRAGMA user_version").fetchone()[0]
    if not 0 <= version <= CURRENT_VERSION:
        raise SchemaError("Database schema is newer than this controller; use the matching release")
    db.execute("BEGIN IMMEDIATE")
    try:
        version = db.execute("PRAGMA user_version").fetchone()[0]
        if not 0 <= version <= CURRENT_VERSION:
            raise SchemaError("Database schema is newer than this controller")
        validate_layout(db, version)
        for next_version in range(version + 1, CURRENT_VERSION + 1):
            for statement in MIGRATIONS[next_version]:
                db.execute(statement)
            db.execute(f"PRAGMA user_version={next_version}")
        validate_layout(db, CURRENT_VERSION)
        db.commit()
    except BaseException:
        db.rollback()
        raise
    return CURRENT_VERSION
