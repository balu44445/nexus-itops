import math
import os
from dataclasses import dataclass
from urllib.parse import urlsplit


def flag(name: str, default: bool) -> bool:
    value = os.getenv(name)
    if value is None:
        return default
    if value.strip().lower() not in {"true", "false"}:
        raise ValueError(f"{name} must be true or false")
    return value.strip().lower() == "true"


def secret(name: str) -> str:
    value = os.getenv(name, "")
    if len(value) < 24 or value.startswith("replace-"):
        raise ValueError(f"{name} must contain a generated secret of at least 24 characters")
    return value


def local_demo_url(value: str) -> str:
    return local_origin(value, "demo", "DEMO_URL")


def local_inventory_url(value: str) -> str:
    return local_origin(value, "inventory", "INVENTORY_URL")


def local_origin(value: str, compose_host: str, variable: str) -> str:
    url = urlsplit(value)
    if (
        url.scheme != "http"
        or url.hostname not in {"127.0.0.1", "localhost", compose_host}
        or url.username
        or url.password
        or url.query
        or url.fragment
        or url.path not in {"", "/"}
    ):
        raise ValueError(f"{variable} must be a local HTTP origin or Compose host {compose_host}")
    return value.rstrip("/")


@dataclass(frozen=True)
class Settings:
    operator_token: str
    approver_token: str
    demo_token: str
    demo_url: str = "http://127.0.0.1:8001"
    inventory_url: str = "http://127.0.0.1:8002"
    db_path: str = "data/nexus.db"
    poll_seconds: float = 2
    failure_threshold: int = 2
    verification_samples: int = 3
    verification_delay: float = 0.2
    approval_ttl_seconds: float = 300
    monitor_enabled: bool = True
    profile: str = "demo"
    execution_enabled: bool | None = None
    demo_controls_enabled: bool | None = None

    def __post_init__(self):
        if self.profile not in {"demo", "staging"}:
            raise ValueError("NEXUS_PROFILE must be demo or staging")
        for name in ("execution_enabled", "demo_controls_enabled"):
            value = getattr(self, name)
            if value is None:
                object.__setattr__(self, name, self.profile == "demo")
            elif type(value) is not bool:
                raise ValueError(f"{name} must be a boolean")
        local_demo_url(self.demo_url)
        local_inventory_url(self.inventory_url)
        tokens = (self.operator_token, self.approver_token, self.demo_token)
        if any(len(t) < 24 for t in tokens) or len(set(tokens)) != 3:
            raise ValueError("Three distinct secrets of at least 24 characters are required")
        if (
            not all(
                math.isfinite(value)
                for value in (self.poll_seconds, self.verification_delay, self.approval_ttl_seconds)
            )
            or self.failure_threshold < 2
            or self.verification_samples < 2
            or self.poll_seconds <= 0
            or self.verification_delay < 0
            or self.approval_ttl_seconds <= 0
        ):
            raise ValueError("Invalid detection, verification, or approval settings")

    @classmethod
    def from_env(cls):
        profile = os.getenv("NEXUS_PROFILE", "demo")
        return cls(
            operator_token=secret("NEXUS_OPERATOR_TOKEN"),
            approver_token=secret("NEXUS_APPROVER_TOKEN"),
            demo_token=secret("DEMO_ADMIN_TOKEN"),
            demo_url=local_demo_url(os.getenv("DEMO_URL", "http://127.0.0.1:8001")),
            inventory_url=local_inventory_url(os.getenv("INVENTORY_URL", "http://127.0.0.1:8002")),
            db_path=os.getenv("NEXUS_DB_PATH", "data/nexus.db"),
            poll_seconds=float(os.getenv("NEXUS_POLL_SECONDS", "2")),
            monitor_enabled=flag("NEXUS_MONITOR_ENABLED", True),
            profile=profile,
            execution_enabled=flag("NEXUS_EXECUTION_ENABLED", profile == "demo"),
            demo_controls_enabled=flag("NEXUS_DEMO_CONTROLS_ENABLED", profile == "demo"),
        )
