from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from uuid import uuid4

from nexus.migrations import migrate
from nexus.models import Incident, now


class Store:
    """Single-worker SQLite store; incident changes and audit events commit together."""

    def __init__(self, path: str):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        try:
            self.schema_version = migrate(self.db)
            self.db.execute("PRAGMA journal_mode=WAL")
        except BaseException:
            self.db.close()
            raise

    def save(
        self,
        incident: Incident,
        actor: str,
        event: str,
        detail: dict | None = None,
        ticket_operation: str | None = None,
        adapter_identity: str | None = None,
    ):
        with self.db:
            self.db.execute(
                "INSERT INTO incidents VALUES (?, ?, ?, ?) ON CONFLICT(id) DO UPDATE SET "
                "status=excluded.status, document=excluded.document",
                (incident.id, incident.service, incident.status, incident.model_dump_json()),
            )
            self._event(incident.id, actor, event, detail or {})
            if ticket_operation:
                if ticket_operation not in {"create", "recovery_note"} or not adapter_identity:
                    raise ValueError("Invalid ticket operation or adapter identity")
                stamp = now()
                job_id = str(uuid4())
                status = "pending"
                if ticket_operation == "recovery_note":
                    create = self.db.execute(
                        "SELECT status FROM ticket_jobs WHERE incident_id=? AND operation='create'",
                        (incident.id,),
                    ).fetchone()
                    if (create and create[0] != "delivered") or (
                        not create and incident.ticket is None
                    ):
                        status = "waiting_for_create"
                inserted = self.db.execute(
                    "INSERT OR IGNORE INTO ticket_jobs VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        job_id,
                        incident.id,
                        ticket_operation,
                        adapter_identity,
                        status,
                        0,
                        stamp,
                        stamp,
                        incident.model_dump_json(),
                        None,
                        None,
                    ),
                ).rowcount
                if inserted:
                    self._event(
                        incident.id,
                        "itsm",
                        "ticket_queued",
                        {
                            "job_id": job_id,
                            "operation": ticket_operation,
                            "status": status,
                        },
                    )

    def _event(self, incident_id, actor, event, detail):
        self.db.execute(
            "INSERT INTO audit(at,incident_id,actor,event,detail) VALUES (?,?,?,?,?)",
            (now(), incident_id, actor, event, json.dumps(detail)),
        )

    def event(self, incident_id, actor, event, detail=None):
        with self.db:
            self._event(incident_id, actor, event, detail or {})

    def issue_auth_session(self, record, actor, stamp, previous=None):
        """Commit identity and audit together; never persist the raw cookie."""
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            self.db.execute("DELETE FROM auth_sessions WHERE expires_at<=?", (stamp,))
            if previous:
                self.db.execute("DELETE FROM auth_sessions WHERE id=?", (previous,))
            if self.db.execute("SELECT count(*) FROM auth_sessions").fetchone()[0] >= 1000:
                raise ValueError("Session capacity reached")
            self.db.execute("INSERT INTO auth_sessions VALUES (?,?,?,?,?,?,?,?)", record)
            self._event(None, actor, "session_started", {"role": record[3], "mode": "oidc"})

    def auth_session(self, session_id, binding, stamp):
        row = self.db.execute(
            "SELECT * FROM auth_sessions WHERE id=? AND binding=? AND expires_at>?",
            (session_id, binding, stamp),
        ).fetchone()
        return dict(row) if row else None

    def revoke_auth_session(self, session_id, actor):
        with self.db:
            self.db.execute("DELETE FROM auth_sessions WHERE id=?", (session_id,))
            self._event(None, actor, "session_ended", {"mode": "oidc"})

    def execution_control(self):
        row = self.db.execute(
            "SELECT seq,at,actor,detail FROM audit WHERE event='execution_control_changed' "
            "AND incident_id IS NULL ORDER BY seq DESC LIMIT 1"
        ).fetchone()
        if row is None:
            return {"paused": False, "revision": 0, "reason": "No runtime pause recorded"}
        try:
            detail = json.loads(row["detail"])
            if (
                type(detail.get("version")) is not int
                or detail.get("version") != 1
                or type(detail.get("paused")) is not bool
                or not isinstance(detail.get("reason"), str)
                or not 8 <= len(detail["reason"].strip()) <= 300
            ):
                raise ValueError("Invalid control record")
            return {
                "paused": detail["paused"],
                "revision": row["seq"],
                "reason": detail["reason"],
                "actor": row["actor"],
                "at": row["at"],
            }
        except (ValueError, TypeError, AttributeError):
            return {
                "paused": True,
                "revision": row["seq"],
                "reason": "Stored control requires review",
                "invalid": True,
            }

    def set_execution_control(self, paused, expected_revision, reason, actor):
        # Serialize the revision check and append; the audit row is the durable control state.
        with self.db:
            self.db.execute("BEGIN IMMEDIATE")
            if self.execution_control()["revision"] != expected_revision:
                raise ValueError("Execution control changed; refresh before retrying")
            self._event(
                None,
                actor,
                "execution_control_changed",
                {"version": 1, "paused": paused, "reason": reason},
            )
        return self.execution_control()

    def get(self, incident_id: str) -> Incident | None:
        row = self.db.execute(
            "SELECT document FROM incidents WHERE id=?", (incident_id,)
        ).fetchone()
        return self._ticket_view(Incident.model_validate_json(row[0])) if row else None

    def list(self, limit: int | None = None, offset: int = 0) -> list[Incident]:
        sql, params = "SELECT document FROM incidents ORDER BY rowid DESC", ()
        if limit is not None:
            sql += " LIMIT ? OFFSET ?"
            params = (limit, offset)
        rows = self.db.execute(sql, params).fetchall()
        return [self._ticket_view(Incident.model_validate_json(r[0])) for r in rows]

    def active(self) -> Incident | None:
        row = self.db.execute(
            "SELECT document FROM incidents WHERE status != 'resolved' LIMIT 1"
        ).fetchone()
        return self._ticket_view(Incident.model_validate_json(row[0])) if row else None

    def _ticket_view(self, incident: Incident) -> Incident:
        jobs = self.ticket_jobs(incident.id, include_payload=False)
        create = next((j for j in jobs if j["operation"] == "create"), None)
        if create:
            incident.ticket = create["result"] if create["status"] == "delivered" else None
        if jobs:
            errors = [j["error"] for j in jobs if j["status"] == "needs_review"]
            incident.ticket_error = errors[-1] if errors else None
        return incident

    def ticket_jobs(
        self,
        incident_id: str | None = None,
        include_payload: bool = True,
        status: str | None = None,
        limit: int | None = None,
    ) -> list[dict]:
        sql, params, conditions = "SELECT * FROM ticket_jobs", (), []
        if incident_id:
            conditions.append("incident_id=?")
            params = (incident_id,)
        if status:
            conditions.append("status=?")
            params += (status,)
        if conditions:
            sql += " WHERE " + " AND ".join(conditions)
        sql += " ORDER BY rowid"
        if limit is not None:
            sql += " LIMIT ?"
            params += (limit,)
        rows = self.db.execute(sql, params).fetchall()
        result = []
        for row in rows:
            job = dict(row)
            job["result"] = json.loads(job["result"]) if job["result"] else None
            if include_payload:
                job["payload"] = json.loads(job["payload"])
            else:
                job.pop("payload")
            result.append(job)
        return result

    def claim_ticket(self, job: dict) -> bool:
        with self.db:
            changed = self.db.execute(
                "UPDATE ticket_jobs SET status='in_flight', attempts=attempts+1, updated_at=? "
                "WHERE id=? AND status='pending'",
                (now(), job["id"]),
            ).rowcount
            if changed:
                self._event(
                    job["incident_id"],
                    "itsm",
                    "ticket_delivery_started",
                    {
                        "job_id": job["id"],
                        "operation": job["operation"],
                    },
                )
        return bool(changed)

    def finish_ticket(self, job: dict, result=None, error: str | None = None):
        status = "needs_review" if error else "delivered"
        event = (
            "ticket_sync_failed"
            if error
            else ("ticket_created" if job["operation"] == "create" else "ticket_recovery_noted")
        )
        with self.db:
            self.db.execute(
                "UPDATE ticket_jobs SET status=?, updated_at=?, result=?, error=? WHERE id=?",
                (
                    status,
                    now(),
                    json.dumps(result) if result is not None else None,
                    error,
                    job["id"],
                ),
            )
            self._event(
                job["incident_id"],
                "itsm",
                event,
                {
                    "job_id": job["id"],
                    "operation": job["operation"],
                    "error": error,
                },
            )
            if not error and job["operation"] == "create":
                self.db.execute(
                    "UPDATE ticket_jobs SET status='pending', updated_at=? WHERE incident_id=? "
                    "AND operation='recovery_note' AND status='waiting_for_create'",
                    (now(), job["incident_id"]),
                )

    def reconcile_ticket(self, job: dict, ticket: dict, actor: str):
        with self.db:
            changed = self.db.execute(
                "UPDATE ticket_jobs SET status='delivered', result=?, error=NULL, updated_at=? "
                "WHERE id=? AND status='needs_review' AND adapter_identity=?",
                (json.dumps(ticket), now(), job["id"], job["adapter_identity"]),
            ).rowcount
            if not changed:
                raise ValueError("Create job changed during reconciliation")
            self._event(
                job["incident_id"],
                actor,
                "ticket_reconciled",
                {
                    "job_id": job["id"],
                    "ticket": ticket,
                    "new_create_dispatched": False,
                },
            )
            self.db.execute(
                "UPDATE ticket_jobs SET status='pending', updated_at=? WHERE incident_id=? "
                "AND operation='recovery_note' AND status='waiting_for_create'",
                (now(), job["incident_id"]),
            )

    def recover_ticket_deliveries(self):
        for job in self.ticket_jobs(include_payload=False, status="in_flight"):
            self.finish_ticket(job, error="DeliveryInterrupted")

    def retry_ticket(self, job: dict, actor: str):
        with self.db:
            changed = self.db.execute(
                "UPDATE ticket_jobs SET status='pending', error=NULL, updated_at=? "
                "WHERE id=? AND status='needs_review'",
                (now(), job["id"]),
            ).rowcount
            if not changed:
                raise ValueError("Ticket job is not awaiting review")
            self._event(
                job["incident_id"],
                actor,
                "ticket_retry_authorized",
                {
                    "job_id": job["id"],
                    "operation": job["operation"],
                    "acknowledge_possible_duplicate": True,
                },
            )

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

    def ticket_metrics(self) -> dict[str, int]:
        counts = dict(
            self.db.execute("SELECT status, COUNT(*) FROM ticket_jobs GROUP BY status").fetchall()
        )
        return {
            f"nexus_ticket_jobs_{status}": counts.get(status, 0)
            for status in ["pending", "in_flight", "needs_review", "waiting_for_create"]
        }

    def close(self):
        self.db.close()
