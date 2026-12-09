from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from nexus.models import Incident, now


class Store:
    """Single-worker SQLite store; incident changes and audit events commit together."""

    def __init__(self, path: str):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS incidents (
                id TEXT PRIMARY KEY, service TEXT NOT NULL, status TEXT NOT NULL,
                document TEXT NOT NULL
            );
            CREATE UNIQUE INDEX IF NOT EXISTS one_active_incident
              ON incidents(service) WHERE status != 'resolved';
            CREATE TABLE IF NOT EXISTS audit (
                seq INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL,
                incident_id TEXT, actor TEXT NOT NULL, event TEXT NOT NULL, detail TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS audit_event_index ON audit(event);
        """)
        self.db.commit()

    def save(self, incident: Incident, actor: str, event: str, detail: dict | None = None):
        with self.db:
            self.db.execute(
                "INSERT INTO incidents VALUES (?, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET "
                "status=excluded.status, document=excluded.document",
                (incident.id, incident.service, incident.status, incident.model_dump_json()),
            )
            self._event(incident.id, actor, event, detail or {})

    def _event(self, incident_id, actor, event, detail):
        self.db.execute(
            "INSERT INTO audit(at,incident_id,actor,event,detail) VALUES (?,?,?,?,?)",
            (now(), incident_id, actor, event, json.dumps(detail)),
        )

    def event(self, incident_id, actor, event, detail=None):
        with self.db:
            self._event(incident_id, actor, event, detail or {})

    def get(self, incident_id: str) -> Incident | None:
        row = self.db.execute(
            "SELECT document FROM incidents WHERE id=?", (incident_id,)
        ).fetchone()
        return Incident.model_validate_json(row[0]) if row else None

    def list(self, limit: int | None = None, offset: int = 0) -> list[Incident]:
        sql, params = "SELECT document FROM incidents ORDER BY rowid DESC", ()
        if limit is not None:
            sql += " LIMIT ? OFFSET ?"
            params = (limit, offset)
        rows = self.db.execute(sql, params).fetchall()
        return [Incident.model_validate_json(r[0]) for r in rows]

    def active(self) -> Incident | None:
        row = self.db.execute(
            "SELECT document FROM incidents WHERE status != 'resolved' LIMIT 1"
        ).fetchone()
        return Incident.model_validate_json(row[0]) if row else None

    def audit(
        self, incident_id: str | None = None, limit: int | None = None, offset: int = 0
    ) -> list[dict]:
        sql = "SELECT * FROM audit"
        params = (incident_id,) if incident_id else ()
        if incident_id:
            sql += " WHERE incident_id=?"
        sql += " ORDER BY seq"
        if limit is not None:
            sql += " LIMIT ? OFFSET ?"
            params += (limit, offset)
        rows = self.db.execute(sql, params).fetchall()
        return [{**dict(row), "detail": json.loads(row["detail"])} for row in rows]

    def metrics(self) -> dict[str, int]:
        totals = self.db.execute(
            "SELECT COUNT(*), COALESCE(SUM(status = 'resolved'), 0) FROM incidents"
        ).fetchone()
        events = dict(
            self.db.execute(
                "SELECT event, COUNT(*) FROM audit WHERE event IN "
                "('remediation_started', 'policy_denied') GROUP BY event"
            ).fetchall()
        )
        return {
            "nexus_incidents_total": totals[0],
            "nexus_recoveries_verified_total": totals[1],
            "nexus_remediations_started_total": events.get("remediation_started", 0),
            "nexus_policy_denials_total": events.get("policy_denied", 0),
        }

    def close(self):
        self.db.close()
