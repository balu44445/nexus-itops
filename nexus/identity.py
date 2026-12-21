"""OIDC browser sign-in using Authlib; short-lived server-side application sessions."""

import hashlib
import json
import math
import re
import secrets
import time
from dataclasses import dataclass

from fastapi import HTTPException
from starlette.responses import RedirectResponse

from nexus.config import identity_url, url_origin
from nexus.models import now


def actor_id(issuer, subject):
    # Stable across role/display-name changes; issuer scopes otherwise identical subjects.
    return "oidc:" + json.dumps([issuer, subject], separators=(",", ":"))


def digest(value):
    return hashlib.sha256(value.encode()).hexdigest()


@dataclass(frozen=True)
class Principal:
    actor: str
    role: str
    csrf: str | None = None


class OAuthStateMiddleware:
    """Initialize after lifespan settings; signed cookies contain only transient flow state."""

    def __init__(self, app, owner):
        self.app, self.owner, self.wrapped = app, owner, None

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and self.owner.state.settings.auth_mode == "oidc":
            if self.wrapped is None:
                from starlette.middleware.sessions import SessionMiddleware

                identity = self.owner.state.identity
                self.wrapped = SessionMiddleware(
                    self.app,
                    secret_key=identity.config.session_secret,
                    session_cookie=identity.flow_cookie,
                    max_age=300,
                    same_site="lax",
                    https_only=identity.secure,
                )
            await self.wrapped(scope, receive, send)
        else:
            await self.app(scope, receive, send)


class Identity:
    def __init__(self, settings, store, transport=None):
        self.settings, self.store, self.config = settings, store, settings.oidc
        if settings.auth_mode != "oidc":
            return
        from authlib.integrations.starlette_client import OAuth

        self.secure = self.config.public_origin.startswith("https:")
        self.cookie = "__Host-nexus_session" if self.secure else "nexus_dev_session"
        self.flow_cookie = "__Host-nexus_oidc" if self.secure else "nexus_dev_oidc"
        kwargs = {
            "scope": "openid",
            "code_challenge_method": "S256",
            "timeout": 5,
            "trust_env": False,
            "follow_redirects": False,
        }
        if transport is not None:
            kwargs["transport"] = transport
        self.remote = OAuth().register(
            "identity",
            client_id=self.config.client_id,
            client_secret=self.config.client_secret,
            server_metadata_url=self.config.issuer.rstrip("/")
            + "/.well-known/openid-configuration",
            client_kwargs=kwargs,
        )

    def session_key(self, request):
        cookie = request.cookies.get(self.cookie, "")
        return digest(cookie) if re.fullmatch(r"[A-Za-z0-9_-]{43}", cookie) else ""

    def authenticate(self, request):
        if self.settings.auth_mode == "local":
            supplied = request.headers.get("X-Nexus-Token", "").encode()
            for role, token in (
                ("operator", self.settings.operator_token),
                ("approver", self.settings.approver_token),
            ):
                if secrets.compare_digest(supplied, token.encode()):
                    return Principal("local-" + role, role)
        else:
            row = self.store.auth_session(
                self.session_key(request), self.config.session_binding, int(time.time())
            )
            if (
                row
                and row["issuer"] == self.config.issuer
                and row["role"] in {"operator", "approver"}
            ):
                who = Principal(actor_id(row["issuer"], row["subject"]), row["role"], row["csrf"])
                if request.method not in {"GET", "HEAD", "OPTIONS"}:
                    self.check_csrf(request, who)
                return who
        self.store.event(None, "anonymous", "authentication_denied")
        raise HTTPException(401, "Sign in to NEXUS" if self.config else "Invalid NEXUS token")

    def check_csrf(self, request, who):
        if request.headers.get("Origin") != self.config.public_origin or not secrets.compare_digest(
            request.headers.get("X-Nexus-CSRF", "").encode(), who.csrf.encode()
        ):
            self.store.event(None, who.actor, "csrf_denied")
            raise HTTPException(403, "Same-origin session confirmation required")

    async def metadata(self):
        metadata = await self.remote.load_server_metadata()
        if metadata.get("issuer") != self.config.issuer:
            raise ValueError("Identity provider issuer mismatch")
        for name in ("authorization_endpoint", "token_endpoint", "jwks_uri"):
            value = metadata.get(name, "")
            identity_url(value, self.config.allow_http_loopback)
            if url_origin(value) != url_origin(self.config.issuer):
                raise ValueError("Identity provider endpoints must share the configured origin")
        if "RS256" not in metadata.get("id_token_signing_alg_values_supported", []):
            raise ValueError("Provider must support the configured ID-token algorithm")
        metadata["id_token_signing_alg_values_supported"] = ["RS256"]

    async def login(self, request):
        if not self.config:
            raise HTTPException(404, "SSO is not enabled")
        request.session.clear()
        try:
            await self.metadata()
            return await self.remote.authorize_redirect(
                request,
                self.config.public_origin + "/auth/callback",
                prompt="login",
                response_mode="query",
            )
        except Exception as exc:
            request.session.clear()
            self.store.event(None, "anonymous", "sign_in_failed", {"error": type(exc).__name__})
            raise HTTPException(503, "Identity provider unavailable; try sign-in again") from None

    async def callback(self, request):
        if not self.config:
            raise HTTPException(404, "SSO is not enabled")
        try:
            await self.metadata()
            token = await self.remote.authorize_access_token(
                request,
                leeway=0,
                claims_options={"iss": {"essential": True, "value": self.config.issuer}},
            )
            claims = token["userinfo"]
            subject, expires = claims.get("sub"), claims.get("exp")
            roles = claims.get(self.config.roles_claim)
            if (
                claims.get("iss") != self.config.issuer
                or not isinstance(subject, str)
                or not 1 <= len(subject) <= 255
                or not isinstance(expires, (int, float))
                or isinstance(expires, bool)
                or not math.isfinite(expires)
                or not isinstance(roles, list)
                or any(not isinstance(r, str) for r in roles)
            ):
                raise ValueError("Invalid verified identity claims")
            mapped = [
                role
                for value, role in (
                    (self.config.operator_role, "operator"),
                    (self.config.approver_role, "approver"),
                )
                if value in roles
            ]
            if len(mapped) != 1:
                raise ValueError("Exactly one application role is required")
            stamp = int(time.time())
            expiry = min(int(expires), stamp + self.config.session_seconds)
            if expiry <= stamp:
                raise ValueError("Expired identity")
            sid, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
            self.store.issue_auth_session(
                (
                    digest(sid),
                    self.config.issuer,
                    subject,
                    mapped[0],
                    self.config.session_binding,
                    csrf,
                    expiry,
                    now(),
                ),
                actor_id(self.config.issuer, subject),
                stamp,
                self.session_key(request),
            )
            response = RedirectResponse("/console", status_code=303)
            response.set_cookie(
                self.cookie,
                sid,
                max_age=expiry - stamp,
                path="/",
                secure=self.secure,
                httponly=True,
                samesite="lax",
            )
            return response
        except Exception as exc:
            # No provider descriptions, codes, tokens, state or claims enter logs/audit.
            self.store.event(None, "anonymous", "sign_in_failed", {"error": type(exc).__name__})
            raise HTTPException(401, "Sign-in failed; start a new sign-in") from None
        finally:
            request.session.clear()

    def logout(self, request, who):
        self.store.revoke_auth_session(self.session_key(request), who.actor)
        request.session.clear()
        response = RedirectResponse("/console", status_code=303)
        response.delete_cookie(
            self.cookie, path="/", secure=self.secure, httponly=True, samesite="lax"
        )
        return response
