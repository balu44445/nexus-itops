import asyncio
from collections import deque
from datetime import UTC, datetime

from nexus.config import Settings
from nexus.models import (
    ALLOWED_ACTIONS,
    DEPENDENCY_ACTION,
    Approval,
    Incident,
    Observation,
    Plan,
    now,
    verified_samples,
)
from nexus.store import Store


class PolicyError(Exception):
    def __init__(self, message: str, status: int = 409):
        super().__init__(message)
        self.status = status


class Engine:
    def __init__(self, settings: Settings, store: Store, demo, itsm):
        self.settings, self.store, self.demo, self.itsm = settings, store, demo, itsm
        self.lock = asyncio.Lock()
        self.bad = deque(maxlen=settings.failure_threshold)
        self.good = deque(maxlen=settings.verification_samples)
        self.monitor_errors = 0
        interrupted = store.active()
        if interrupted and interrupted.status == "remediating":
            interrupted.status = "failed"
            interrupted.approval = None
            store.save(interrupted, "system", "execution_interrupted")

    def get(self, incident_id: str) -> Incident:
        incident = self.store.get(incident_id)
        if incident is None:
            raise PolicyError("Incident not found", 404)
        return incident

    def deny(self, incident: Incident, actor: str, message: str):
        self.store.event(incident.id, actor, "policy_denied", {"reason": message})
        raise PolicyError(message)

    @staticmethod
    def diagnosis(scenario: str | None) -> str:
        if scenario == "memory_pressure":
            return (
                "Synthetic memory pressure in demo-orders: repeated health and order HTTP 503, "
                "memory >=90%, active fault identifier, and allocation-guard log agree. "
                "This identifies the injected demo fault; it is not a real memory-leak diagnosis."
            )
        if scenario == "dependency_outage":
            return (
                "Injected inventory dependency outage: order and health HTTP 503, an explicit "
                "inventory_unavailable order error, normal order-service memory, and independent "
                "inventory health/stock HTTP 503 with matching fault ID and guard log. "
                "This identifies the controlled local availability fault; "
                "the underlying cause of an arbitrary network outage is not inferred."
            )
        return "Service unhealthy; evidence does not match an allowlisted scenario. Manual review."

    @staticmethod
    def make_plan(observation: Observation) -> Plan | None:
        t = observation.telemetry
        if observation.scenario == "memory_pressure":
            return Plan(
                fault_id=t.fault_id,
                boot_id=t.boot_id,
                order_boot_id=t.boot_id,
                dependency_boot_id=observation.dependency.telemetry.boot_id,
            )
        if observation.scenario == "dependency_outage":
            dependency = observation.dependency.telemetry
            return Plan(
                action=DEPENDENCY_ACTION,
                target="demo-inventory",
                fault_id=dependency.fault_id,
                boot_id=dependency.boot_id,
                order_boot_id=t.boot_id,
                dependency_boot_id=dependency.boot_id,
                description="Clear the injected availability fault in local inventory",
            )
        return None

    async def sync_ticket(self, incident: Incident, recovered: bool = False):
        try:
            if not recovered:
                incident.ticket = await self.itsm.create(incident)
            elif incident.ticket:
                await self.itsm.recovery_note(incident)
            else:
                return
            incident.ticket_error = None
            self.store.save(
                incident,
                "itsm",
                "ticket_recovery_noted" if recovered else "ticket_created",
                {"mode": self.itsm.mode},
            )
        except Exception as exc:
            # Ticketing failure must not enable or prevent local recovery; no automatic POST retry.
            incident.ticket_error = type(exc).__name__
            self.store.save(incident, "itsm", "ticket_sync_failed", {"error": type(exc).__name__})

    async def resolve(self, incident: Incident, samples: list[Observation], kind: str):
        incident.status = "resolved"
        incident.resolved_at = now()
        incident.verification = samples
        incident.recovery_kind = kind
        incident.approval = None
        self.store.save(
            incident,
            "verifier",
            "recovery_verified",
            {
                "kind": kind,
                "required_samples": self.settings.verification_samples,
                "verification": [o.model_dump() for o in samples],
            },
        )
        self.bad.clear()
        self.good.clear()
        await self.sync_ticket(incident, recovered=True)

    async def scan(self, actor: str = "monitor") -> Incident | None:
        async with self.lock:
            observation = await self.demo.observe()
            active = self.store.active()
            if observation.healthy:
                self.bad.clear()
                self.good.append(observation)
                if active and verified_samples(list(self.good), self.settings.verification_samples):
                    await self.resolve(active, list(self.good), "external_recovery")
                return active
            self.good.clear()
            self.bad.append(observation)
            if len(self.bad) < self.settings.failure_threshold:
                return active
            evidence = list(self.bad)
            candidates = [self.make_plan(o) for o in evidence]
            known = (
                all(p is not None for p in candidates)
                and len({p.signature for p in candidates if p is not None}) == 1
            )
            plan = candidates[-1] if known else None
            if active is None:
                active = Incident(
                    status="awaiting_approval" if known else "manual_review",
                    diagnosis=self.diagnosis(observation.scenario if known else None),
                    evidence=evidence,
                    plan=plan,
                )
                self.store.save(
                    active,
                    actor,
                    "incident_detected",
                    {
                        "known_fault": known,
                        "plan": plan.model_dump() if plan else None,
                        "evidence": [o.model_dump() for o in evidence],
                    },
                )
                await self.sync_ticket(active)
            elif (plan is None and active.plan is not None) or (
                plan is not None
                and (active.plan is None or plan.signature != active.plan.signature)
            ):
                active.plan, active.approval = plan, None
                active.evidence = evidence
                active.diagnosis = self.diagnosis(observation.scenario if known else None)
                active.status = "awaiting_approval" if known else "manual_review"
                self.store.save(
                    active,
                    actor,
                    "plan_replaced",
                    {
                        "known_fault": known,
                        "plan": plan.model_dump() if plan else None,
                        "evidence": [o.model_dump() for o in evidence],
                    },
                )
            return active

    async def preflight(self, incident: Incident, actor: str):
        observed = await self.demo.observe()
        plan, candidate = incident.plan, self.make_plan(observed)
        if not (plan and candidate and candidate.signature == plan.signature):
            self.deny(incident, actor, "Fresh evidence does not match this plan; scan again")

    async def approve(self, incident_id: str, plan_id: str, actor: str) -> Incident:
        async with self.lock:
            incident = self.get(incident_id)
            if not incident.plan or incident.plan.id != plan_id:
                self.deny(incident, actor, "Unknown or stale plan")
            if incident.status not in {"awaiting_approval", "approved", "failed"}:
                self.deny(incident, actor, "Incident cannot be approved in its current state")
            await self.preflight(incident, actor)
            incident.approval = Approval(actor=actor, plan_id=plan_id)
            incident.status = "approved"
            self.store.save(
                incident,
                actor,
                "plan_approved",
                {
                    "plan_id": plan_id,
                    "plan": incident.plan.model_dump(),
                    "approval": incident.approval.model_dump(),
                },
            )
            return incident

    async def remediate(self, incident_id, plan_id, action, dry_run, actor):
        async with self.lock:
            incident = self.get(incident_id)
            if action not in ALLOWED_ACTIONS or not incident.plan or action != incident.plan.action:
                self.deny(incident, actor, "Action is not allowlisted for this incident")
            if incident.plan.id != plan_id or incident.status == "resolved":
                self.deny(incident, actor, "Unknown, stale, or completed plan")
            await self.preflight(incident, actor)
            if dry_run:
                self.store.event(
                    incident.id, actor, "dry_run", {"plan_id": plan_id, "action": action}
                )
                return {
                    "dry_run": True,
                    "would_execute": incident.plan.model_dump(),
                    "changed": False,
                }
            approval = incident.approval
            if incident.status != "approved" or not approval or approval.plan_id != plan_id:
                self.deny(incident, actor, "A separate approver must approve this exact plan")
            age = (datetime.now(UTC) - datetime.fromisoformat(approval.approved_at)).total_seconds()
            if age < 0 or age > self.settings.approval_ttl_seconds:
                self.deny(incident, actor, "Approval expired; request approval again")
            if approval.actor == actor:
                self.deny(incident, actor, "Approver and executor must be different principals")
            incident.status = "remediating"
            incident.approval = None  # Consume before side effect; failures require a new approval.
            self.store.save(
                incident,
                actor,
                "remediation_started",
                {
                    "action": action,
                    "plan": incident.plan.model_dump(),
                    "approval": approval.model_dump(),
                    "policy": {
                        "approval_ttl_seconds": self.settings.approval_ttl_seconds,
                        "verification_samples": self.settings.verification_samples,
                    },
                },
            )
            try:
                await self.demo.restore(incident.plan)
                samples = []
                for _ in range(self.settings.verification_samples):
                    await asyncio.sleep(self.settings.verification_delay)
                    samples.append(await self.demo.observe())
                incident.verification = samples
                if verified_samples(samples, self.settings.verification_samples, incident.plan):
                    await self.resolve(incident, samples, "approved_remediation")
                else:
                    incident.status = "failed"
                    self.store.save(incident, "verifier", "verification_failed")
            except asyncio.CancelledError:
                incident.status = "failed"
                self.store.save(incident, "system", "execution_interrupted")
                raise
            except Exception as exc:
                incident.status = "failed"
                self.store.save(
                    incident, actor, "remediation_failed", {"error": type(exc).__name__}
                )
            return {"dry_run": False, "incident": incident.model_dump()}
