import hashlib
import json
import math
import os
from dataclasses import dataclass, field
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


def identity_url(value: str, allow_http: bool = False, origin_only: bool = False) -> str:
    """HTTPS endpoints, or explicitly enabled loopback HTTP for development."""
    try:
        url = urlsplit(value)
        valid = (
            value.isascii()
            and len(value) <= 2048
            and not any(ord(c) <= 32 for c in value)
            and url.hostname
            and not (url.username or url.password or url.query or url.fragment)
            and (
                url.scheme == "https"
                or (
                    allow_http
                    and url.scheme == "http"
                    and url.hostname in {"localhost", "127.0.0.1", "::1"}
                )
            )
            and (not origin_only or url.path in {"", "/"})
            and (url.port is None or 1 <= url.port <= 65535)
        )
    except (ValueError, TypeError):
        valid = False
    if not valid:
        raise ValueError("Invalid identity endpoint or public origin")
    return value.rstrip("/") if origin_only else value


def url_origin(value: str) -> str:
    url = urlsplit(value)
    host = url.hostname.lower()
    if ":" in host:
        host = f"[{host}]"
    port = url.port
    suffix = f":{port}" if port and port != (443 if url.scheme == "https" else 80) else ""
    return f"{url.scheme}://{host}{suffix}"


@dataclass(frozen=True)
class OIDCSettings:
    issuer: str
    client_id: str
    client_secret: str = field(repr=False)
    session_secret: str = field(repr=False)
    public_origin: str
    allow_http_loopback: bool = False
    session_seconds: int = 300
    roles_claim: str = "nexus_roles"
    operator_role: str = "nexus-operator"
    approver_role: str = "nexus-approver"

    def __post_init__(self):
        if type(self.allow_http_loopback) is not bool:
            raise ValueError("OIDC loopback setting must be a boolean")
        identity_url(self.issuer, self.allow_http_loopback)
        identity_url(self.public_origin, self.allow_http_loopback, True)
        object.__setattr__(self, "public_origin", url_origin(self.public_origin))
        if (
            not self.client_id
            or len(self.client_id) > 200
            or len(self.client_secret) < 24
            or len(self.session_secret) < 32
            or self.client_secret == self.session_secret
            or type(self.session_seconds) is not int
            or not 60 <= self.session_seconds <= 900
            or not self.roles_claim.isidentifier()
            or len(self.roles_claim) > 64
            or not self.operator_role
            or not self.approver_role
            or self.operator_role == self.approver_role
        ):
            raise ValueError("Invalid OIDC client, session, or role configuration")

    @property
    def policy_binding(self):
        value = [
            self.issuer,
            self.client_id,
            self.public_origin,
            self.roles_claim,
            self.operator_role,
            self.approver_role,
            self.session_seconds,
        ]
        return hashlib.sha256(json.dumps(value, separators=(",", ":")).encode()).hexdigest()

    @property
    def session_binding(self):
        return hashlib.sha256((self.policy_binding + self.session_secret).encode()).hexdigest()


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
    auth_mode: str = "local"
    oidc: OIDCSettings | None = None

    def __post_init__(self):
        if self.profile not in {"demo", "staging"}:
            raise ValueError("NEXUS_PROFILE must be demo or staging")
        if self.auth_mode not in {"local", "oidc"}:
            raise ValueError("NEXUS_AUTH_MODE must be local or oidc")
        if self.auth_mode == "oidc" and (self.profile != "staging" or self.oidc is None):
            raise ValueError(
                "OIDC requires the staging profile and explicit identity configuration"
            )
        if self.auth_mode == "local" and self.oidc is not None:
            raise ValueError("OIDC configuration requires OIDC auth mode")
        for name in ("execution_enabled", "demo_controls_enabled"):
            value = getattr(self, name)
            if value is None:
                object.__setattr__(self, name, self.profile == "demo")
            elif type(value) is not bool:
                raise ValueError(f"{name} must be a boolean")
        local_demo_url(self.demo_url)
        local_inventory_url(self.inventory_url)
        tokens = (
            (self.operator_token, self.approver_token, self.demo_token)
            if self.auth_mode == "local"
            else (self.demo_token,)
        )
        if any(len(t) < 24 for t in tokens) or len(set(tokens)) != len(tokens):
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
        auth_mode = os.getenv("NEXUS_AUTH_MODE", "local")
        oidc = None
        if auth_mode == "oidc":
            oidc = OIDCSettings(
                issuer=os.getenv("NEXUS_OIDC_ISSUER", ""),
                client_id=os.getenv("NEXUS_OIDC_CLIENT_ID", ""),
                client_secret=secret("NEXUS_OIDC_CLIENT_SECRET"),
                session_secret=secret("NEXUS_OIDC_SESSION_SECRET"),
                public_origin=os.getenv("NEXUS_PUBLIC_ORIGIN", ""),
                allow_http_loopback=flag("NEXUS_OIDC_ALLOW_HTTP_LOOPBACK", False),
                session_seconds=int(os.getenv("NEXUS_OIDC_SESSION_SECONDS", "300")),
                roles_claim=os.getenv("NEXUS_OIDC_ROLES_CLAIM", "nexus_roles"),
                operator_role=os.getenv("NEXUS_OIDC_OPERATOR_ROLE", "nexus-operator"),
                approver_role=os.getenv("NEXUS_OIDC_APPROVER_ROLE", "nexus-approver"),
            )
        return cls(
            operator_token=secret("NEXUS_OPERATOR_TOKEN") if auth_mode == "local" else "",
            approver_token=secret("NEXUS_APPROVER_TOKEN") if auth_mode == "local" else "",
            demo_token=secret("DEMO_ADMIN_TOKEN"),
            demo_url=local_demo_url(os.getenv("DEMO_URL", "http://127.0.0.1:8001")),
            inventory_url=local_inventory_url(os.getenv("INVENTORY_URL", "http://127.0.0.1:8002")),
            db_path=os.getenv("NEXUS_DB_PATH", "data/nexus.db"),
            poll_seconds=float(os.getenv("NEXUS_POLL_SECONDS", "2")),
            monitor_enabled=flag("NEXUS_MONITOR_ENABLED", True),
            profile=profile,
            auth_mode=auth_mode,
            oidc=oidc,
            execution_enabled=flag("NEXUS_EXECUTION_ENABLED", profile == "demo"),
            demo_controls_enabled=flag("NEXUS_DEMO_CONTROLS_ENABLED", profile == "demo"),
        )
