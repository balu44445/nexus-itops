import asyncio
from collections import deque
from datetime import UTC, datetime

from nexus.config import Settings
from nexus.itsm import MockServiceNow
from nexus.models import (
    ALLOWED_ACTIONS,
    DEPENDENCY_ACTION,
    Approval,
    Incident,
    Observation,
    Plan,
    TicketLookup,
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
        self.ticket_lock = asyncio.Lock()
        self.bad = deque(maxlen=settings.failure_threshold)
        self.good = deque(maxlen=settings.verification_samples)
        self.monitor_errors = 0
        self.store.recover_ticket_deliveries()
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

    def controls(self):
        control = self.store.execution_control()
        return {
            **control,
            "execution_enabled": self.settings.execution_enabled and not control["paused"],
            "deployment_allows_execution": self.settings.execution_enabled,
            "demo_controls_enabled": self.settings.demo_controls_enabled,
            "profile": self.settings.profile,
        }

    def set_execution_control(self, body, actor, role=None):
        # Internal legacy callers may omit the role only in local mode.
        if role is None and self.settings.auth_mode == "local":
            role = actor.removeprefix("local-") if actor.startswith("local-") else None
        if not body.paused and role != "approver":
            self.store.event(None, actor, "authorization_denied", {"required": "local-approver"})
            raise PolicyError("Only an approver can resume execution", 403)
        if not body.paused and not self.settings.execution_enabled:
            raise PolicyError("Execution is disabled by deployment configuration")
        try:
            self.store.set_execution_control(
                body.paused, body.expected_revision, body.reason, actor
            )
        except ValueError as exc:
            raise PolicyError(str(exc)) from None
        return self.controls()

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
        operation = "recovery_note" if recovered else "create"
        async with self.ticket_lock:
            jobs = self.store.ticket_jobs(incident.id)
            for job in jobs:
                if job["operation"] == operation and job["status"] == "pending":
                    await self._deliver_ticket(job)
        fresh = self.get(incident.id)
        incident.ticket, incident.ticket_error = fresh.ticket, fresh.ticket_error

    async def inject_demo(self, scenario: str, actor: str):
        if not self.settings.demo_controls_enabled:
            self.store.event(None, actor, "demo_injection_denied", {"reason": "disabled"})
            raise PolicyError("Demo fault injection is disabled by deployment configuration", 403)
        choices = {
            "memory-pressure": ("memory-pressure", 0, 0),
            "dependency-outage": ("dependency-outage", 0, 0),
            "ticket-failure": ("memory-pressure", 1, 0),
            "ticket-reconciliation": ("memory-pressure", 0, 1),
        }
        if scenario not in choices:
            raise PolicyError("Demo scenario is not allowlisted", 422)
        async with self.lock:
            if not isinstance(self.itsm, MockServiceNow) or self.itsm.mode != "mock":
                raise PolicyError("Console fault injection requires the local mock ITSM adapter")
            if self.store.active() is not None or not (await self.demo.observe()).healthy:
                raise PolicyError("Resolve the current incident and restore both services first")
            async with self.ticket_lock:
                if any(self.store.ticket_metrics().values()):
                    raise PolicyError("Finish pending delivery and review jobs before another demo")
                fault, failures, lost_acks = choices[scenario]
                previous = self.itsm.fail_creates, self.itsm.lose_ack_creates
                self.itsm.fail_creates, self.itsm.lose_ack_creates = failures, lost_acks
                try:
                    result = await self.demo.inject_fault(fault)
                except Exception as exc:
                    self.itsm.fail_creates, self.itsm.lose_ack_creates = previous
                    self.store.event(
                        None,
                        actor,
                        "demo_injection_unconfirmed",
                        {"scenario": scenario, "error": type(exc).__name__},
                    )
                    raise PolicyError(
                        "Demo injection was not confirmed; refresh health before retrying", 502
                    ) from None
                self.store.event(
                    None,
                    actor,
                    "demo_fault_injected",
                    {"scenario": scenario, "fault_id": result["fault_id"]},
                )
                return {"scenario": scenario, **result}

    async def _deliver_ticket(self, job: dict):
        if job["adapter_identity"] != self.itsm.identity:
            self.store.finish_ticket(job, error="AdapterIdentityChanged")
            return
        current = self.get(job["incident_id"])
        if job["operation"] == "recovery_note" and current.ticket is None:
            return  # Leave queued until create is delivered or explicitly reconciled by retry.
        if job["operation"] == "recovery_note":
            create = next(
                (
                    j
                    for j in self.store.ticket_jobs(current.id, include_payload=False)
                    if j["operation"] == "create"
                ),
                None,
            )
            if current.ticket.get("mode") != self.itsm.mode:
                self.store.finish_ticket(job, error="TicketModeChanged")
                return
            if create and create["adapter_identity"] != self.itsm.identity:
                self.store.finish_ticket(job, error="TicketOriginChanged")
                return
            if create is None and self.itsm.mode == "rest":
                self.store.finish_ticket(job, error="LegacyTicketOriginUnknown")
                return
        if not self.store.claim_ticket(job):
            return
        try:
            snapshot = Incident.model_validate(job["payload"])
            if job["operation"] == "create":
                result = await self.itsm.create(snapshot)
                if not isinstance(result, dict) or result.get("mode") != self.itsm.mode:
                    raise ValueError("Invalid ticket adapter result")
            else:
                snapshot.ticket = current.ticket
                await self.itsm.recovery_note(snapshot)
                result = {"noted": True}
            self.store.finish_ticket(job, result=result)
        except asyncio.CancelledError:
            self.store.finish_ticket(job, error="DeliveryInterrupted")
            raise
        except Exception as exc:
            # An ambiguous POST may already have created a ticket: never automatically replay it.
            self.store.finish_ticket(job, error=type(exc).__name__)

    async def deliver_tickets(self):
        async with self.ticket_lock:
            for job in self.store.ticket_jobs(status="pending", limit=2):
                await self._deliver_ticket(job)

    async def retry_ticket(self, incident_id, operation, acknowledged, actor):
        async with self.ticket_lock:
            incident = self.get(incident_id)
            if not acknowledged:
                self.deny(
                    incident, actor, "Explicit duplicate-delivery acknowledgement is required"
                )
            job = next(
                (j for j in self.store.ticket_jobs(incident_id) if j["operation"] == operation),
                None,
            )
            if not job or job["status"] != "needs_review":
                self.deny(incident, actor, "Only a ticket job awaiting review may be retried")
            if job["adapter_identity"] != self.itsm.identity:
                self.deny(incident, actor, "Restore the original adapter instance before retrying")
            if operation == "create":
                lookup = await self.lookup_ticket(incident, actor)
                if not lookup.empty:
                    self.deny(
                        incident,
                        actor,
                        "Existing or ambiguous ticket evidence; reconcile before retrying",
                    )
            self.store.retry_ticket(job, actor)
            updated = next(j for j in self.store.ticket_jobs(incident_id) if j["id"] == job["id"])
            await self._deliver_ticket(updated)
            return self.store.ticket_jobs(incident_id, include_payload=False)

    async def lookup_ticket(self, incident: Incident, actor: str) -> TicketLookup:
        try:
            lookup = TicketLookup.model_validate(await self.itsm.lookup(incident.id))
            if any(
                m.mode != self.itsm.mode or m.correlation_id != incident.id for m in lookup.matches
            ):
                raise ValueError("Lookup correlation or mode mismatch")
            return lookup
        except Exception as exc:
            self.store.event(
                incident.id, actor, "ticket_lookup_failed", {"error": type(exc).__name__}
            )
            raise PolicyError("Ticket lookup failed; delivery remains in review", 502) from None

    async def reconcile_ticket(self, incident_id, dry_run, expected_sys_id, actor):
        async with self.ticket_lock:
            incident = self.get(incident_id)
            job = next(
                (j for j in self.store.ticket_jobs(incident_id) if j["operation"] == "create"), None
            )
            if not job or job["status"] != "needs_review":
                self.deny(incident, actor, "Only a create job awaiting review may be reconciled")
            if job["adapter_identity"] != self.itsm.identity:
                self.deny(incident, actor, "Lookup must use the original adapter instance")
            if not dry_run and not expected_sys_id:
                self.deny(incident, actor, "Preview the match and provide its expected sys_id")
            lookup = await self.lookup_ticket(incident, actor)
            candidate = lookup.unique_match
            if candidate is None:
                reason = "no_visible_match" if lookup.empty else "ambiguous_or_incomplete_lookup"
                self.store.event(
                    incident.id,
                    actor,
                    "ticket_reconciliation_unresolved",
                    {"job_id": job["id"], "reason": reason},
                )
                return {
                    "attached": False,
                    "dry_run": dry_run,
                    "reason": reason,
                    "lookup": lookup.model_dump(),
                }
            if dry_run:
                self.store.event(
                    incident.id,
                    actor,
                    "ticket_reconciliation_preview",
                    {"job_id": job["id"], "candidate": candidate.model_dump()},
                )
                return {
                    "attached": False,
                    "dry_run": True,
                    "candidate": candidate.model_dump(),
                    "lookup": lookup.model_dump(),
                }
            if expected_sys_id != candidate.sys_id:
                self.deny(incident, actor, "The fresh match differs from the expected ticket")
            ticket = candidate.model_dump()
            ticket["reconciled"] = True
            self.store.reconcile_ticket(job, ticket, actor)
            return {
                "attached": True,
                "dry_run": False,
                "ticket": ticket,
                "jobs": self.store.ticket_jobs(incident_id, include_payload=False),
            }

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
            ticket_operation="recovery_note",
            adapter_identity=self.itsm.identity,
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
                    ticket_operation="create",
                    adapter_identity=self.itsm.identity,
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
            binding = self.settings.oidc.policy_binding if self.settings.oidc else None
            incident.approval = Approval(actor=actor, plan_id=plan_id, auth_binding=binding)
            incident.status = "approved"
            self.store.save(
                incident,
                actor,
                "plan_approved",
                {
                    "actor_role": "approver",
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
            binding = self.settings.oidc.policy_binding if self.settings.oidc else None
            if approval.auth_binding != binding:
                self.deny(incident, actor, "Identity policy changed; request approval again")
            age = (datetime.now(UTC) - datetime.fromisoformat(approval.approved_at)).total_seconds()
            if age < 0 or age > self.settings.approval_ttl_seconds:
                self.deny(incident, actor, "Approval expired; request approval again")
            if approval.actor == actor:
                self.deny(incident, actor, "Approver and executor must be different principals")
            # Last synchronous check before committing intent and issuing the side effect.
            # A pause arriving during the awaited preflight is observed here as well.
            if not self.controls()["execution_enabled"]:
                self.deny(incident, actor, "Recovery execution is paused or disabled")
            incident.status = "remediating"
            incident.approval = None  # Consume before side effect; failures require a new approval.
            self.store.save(
                incident,
                actor,
                "remediation_started",
                {
                    "actor_role": "operator",
                    "action": action,
                    "plan": incident.plan.model_dump(),
                    "approval": approval.model_dump(),
                    "policy": {
                        "approval_ttl_seconds": self.settings.approval_ttl_seconds,
                        "verification_samples": self.settings.verification_samples,
                        "auth_binding": binding,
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
                if incident.status != "resolved":
                    incident.status = "failed"
                    self.store.save(incident, "system", "execution_interrupted")
                raise
            except Exception as exc:
                if self.get(incident.id).status == "resolved":
                    self.store.event(
                        incident.id, "itsm", "post_recovery_error", {"error": type(exc).__name__}
                    )
                else:
                    incident.status = "failed"
                    incident.resolved_at = incident.recovery_kind = None
                    self.store.save(
                        incident, actor, "remediation_failed", {"error": type(exc).__name__}
                    )
            return {"dry_run": False, "incident": self.get(incident.id).model_dump()}
