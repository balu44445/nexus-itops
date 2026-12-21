from datetime import UTC, datetime
from typing import Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator

ACTION = "restore_demo_memory"
DEPENDENCY_ACTION = "restore_inventory_availability"
ALLOWED_ACTIONS = frozenset({ACTION, DEPENDENCY_ACTION})


def now() -> str:
    return datetime.now(UTC).isoformat()


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ExecutionControlRequest(StrictModel):
    paused: bool = Field(strict=True)
    expected_revision: int = Field(ge=0, strict=True)
    reason: str = Field(min_length=8, max_length=300)

    @model_validator(mode="after")
    def meaningful_reason(self):
        self.reason = self.reason.strip()
        if len(self.reason) < 8 or any(ord(char) < 32 for char in self.reason):
            raise ValueError("Provide a single-line reason of at least eight characters")
        return self


class Telemetry(StrictModel):
    service: Literal["demo-orders"]
    boot_id: str = Field(min_length=1, max_length=64)
    fault_id: str | None = Field(max_length=64)
    fault: Literal["memory_pressure"] | None
    memory_percent: float = Field(ge=0, le=100)
    logs: list[str] = Field(max_length=20)


class InventoryTelemetry(StrictModel):
    service: Literal["demo-inventory"]
    boot_id: str = Field(min_length=1, max_length=64)
    fault_id: str | None = Field(max_length=64)
    fault: Literal["dependency_outage"] | None
    logs: list[str] = Field(max_length=20)


class DependencyObservation(BaseModel):
    health_status: int | None = None
    stock_status: int | None = None
    telemetry: InventoryTelemetry | None = None
    errors: list[str] = Field(default_factory=list)

    @property
    def healthy(self) -> bool:
        t = self.telemetry
        return bool(
            self.health_status == 200
            and self.stock_status == 200
            and t
            and t.fault is None
            and t.fault_id is None
        )

    @property
    def known_outage(self) -> bool:
        t = self.telemetry
        return bool(
            self.health_status == 503
            and self.stock_status == 503
            and t
            and t.fault == "dependency_outage"
            and t.fault_id
            and "inventory_guard: injected dependency outage" in t.logs
        )


class Observation(BaseModel):
    observed_at: str = Field(default_factory=now)
    health_status: int | None
    order_status: int | None
    telemetry: Telemetry | None = None
    dependency: DependencyObservation | None = None
    order_error: Literal["inventory_unavailable"] | None = None
    errors: list[str] = Field(default_factory=list)

    @property
    def healthy(self) -> bool:
        return (
            self.health_status == 200
            and self.order_status == 200
            and self.telemetry is not None
            and self.telemetry.fault is None
            and self.telemetry.fault_id is None
            and self.telemetry.memory_percent < 90
            and self.dependency is not None
            and self.dependency.healthy
        )

    @property
    def known_fault(self) -> bool:
        return self.scenario is not None

    @property
    def scenario(self) -> Literal["memory_pressure", "dependency_outage"] | None:
        t = self.telemetry
        failing = self.health_status == 503 and self.order_status == 503
        if (
            failing
            and t
            and t.fault == "memory_pressure"
            and t.fault_id
            and t.memory_percent >= 90
            and "allocation_guard: synthetic memory pressure" in t.logs
            and self.dependency
            and self.dependency.healthy
            and self.order_error is None
        ):
            return "memory_pressure"
        if (
            failing
            and t
            and t.fault is None
            and t.fault_id is None
            and t.memory_percent < 90
            and self.order_error == "inventory_unavailable"
            and self.dependency
            and self.dependency.known_outage
        ):
            return "dependency_outage"
        return None


class Plan(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid4()))
    action: Literal["restore_demo_memory", "restore_inventory_availability"] = ACTION
    target: Literal["demo-orders", "demo-inventory"] = "demo-orders"
    fault_id: str
    boot_id: str
    order_boot_id: str | None = None  # Optional only to read v0.1 incident history.
    dependency_boot_id: str | None = None
    description: str = "Clear the injected memory-pressure flag in the isolated demo service"

    @model_validator(mode="after")
    def action_target_match(self):
        expected = "demo-orders" if self.action == ACTION else "demo-inventory"
        if self.target != expected:
            raise ValueError("Action and target do not match")
        return self

    @property
    def signature(self) -> tuple:
        return (
            self.action,
            self.target,
            self.fault_id,
            self.boot_id,
            self.order_boot_id,
            self.dependency_boot_id,
        )


def verified_samples(samples: list[Observation], required: int, plan: Plan | None = None) -> bool:
    if required < 2 or len(samples) < required or not all(o.healthy for o in samples):
        return False
    identities = {(o.telemetry.boot_id, o.dependency.telemetry.boot_id) for o in samples}
    if len(identities) != 1:
        return False
    return plan is None or identities == {(plan.order_boot_id, plan.dependency_boot_id)}


class Approval(BaseModel):
    actor: str
    plan_id: str
    approved_at: str = Field(default_factory=now)
    auth_binding: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")


class Incident(BaseModel):
    id: str = Field(default_factory=lambda: str(uuid4()))
    service: str = "demo-orders"
    status: Literal[
        "awaiting_approval", "manual_review", "approved", "remediating", "resolved", "failed"
    ]
    created_at: str = Field(default_factory=now)
    resolved_at: str | None = None
    diagnosis: str
    evidence: list[Observation]
    plan: Plan | None = None
    approval: Approval | None = None
    verification: list[Observation] = Field(default_factory=list)
    ticket: dict | None = None
    ticket_error: str | None = None
    recovery_kind: str | None = None


class ApproveRequest(StrictModel):
    plan_id: str


class RemediateRequest(StrictModel):
    plan_id: str
    action: str
    dry_run: bool = True


class TicketRetryRequest(StrictModel):
    operation: Literal["create", "recovery_note"]
    acknowledge_possible_duplicate: bool = False


class TicketReconcileRequest(StrictModel):
    dry_run: bool = True
    expected_sys_id: str | None = Field(default=None, min_length=1, max_length=64)


class DemoIncidentRequest(StrictModel):
    scenario: Literal[
        "memory-pressure", "dependency-outage", "ticket-failure", "ticket-reconciliation"
    ]


class TicketMatch(StrictModel):
    mode: Literal["mock", "rest"]
    sys_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    number: str = Field(min_length=1, max_length=80)
    correlation_id: str = Field(min_length=1, max_length=64)


class TicketLookup(StrictModel):
    matches: list[TicketMatch] = Field(max_length=2)
    total_count: int | None = Field(default=None, ge=0)
    has_more: bool = False

    @property
    def unique_match(self) -> TicketMatch | None:
        if len(self.matches) == 1 and self.total_count in {None, 1} and not self.has_more:
            return self.matches[0]
        return None

    @property
    def empty(self) -> bool:
        return not self.matches and self.total_count in {None, 0} and not self.has_more
