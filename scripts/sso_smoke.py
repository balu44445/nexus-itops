"""Real Keycloak + Chromium interoperability on disposable loopback services only."""

import json
import os
import secrets
import socket
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

import httpx
from common import ROOT

from scripts.browser_lab import browser_lab
from scripts.compose_smoke import clean_environment, execute, preflight, require

KEYCLOAK_IMAGE = "quay.io/keycloak/keycloak:26.8.3"
STAGE = "prerequisites"


def checkpoint(value):
    global STAGE
    STAGE = value
    print(json.dumps({"stage": value}), flush=True)


def realm(origin, client_secret, passwords):
    return {
        "realm": "nexus",
        "enabled": True,
        "sslRequired": "none",
        "registrationAllowed": False,
        "resetPasswordAllowed": False,
        "roles": {"realm": [{"name": "nexus-operator"}, {"name": "nexus-approver"}]},
        "clients": [
            {
                "clientId": "nexus",
                "enabled": True,
                "protocol": "openid-connect",
                "publicClient": False,
                "secret": client_secret,
                "clientAuthenticatorType": "client-secret",
                "standardFlowEnabled": True,
                "directAccessGrantsEnabled": False,
                "implicitFlowEnabled": False,
                "serviceAccountsEnabled": False,
                "redirectUris": [origin + "/auth/callback"],
                "webOrigins": [origin],
                "attributes": {"pkce.code.challenge.method": "S256"},
                "protocolMappers": [
                    {
                        "name": "nexus-roles",
                        "protocol": "openid-connect",
                        "protocolMapper": "oidc-usermodel-realm-role-mapper",
                        "config": {
                            "claim.name": "nexus_roles",
                            "jsonType.label": "String",
                            "multivalued": "true",
                            "id.token.claim": "true",
                            "access.token.claim": "false",
                            "userinfo.token.claim": "false",
                        },
                    }
                ],
            }
        ],
        "users": [
            {
                "username": role,
                "enabled": True,
                "emailVerified": True,
                "firstName": "Nexus",
                "lastName": role,
                "email": role + "@example.test",
                "realmRoles": ["nexus-" + role],
                "requiredActions": [],
                "credentials": [{"type": "password", "value": password, "temporary": False}],
            }
            for role, password in passwords.items()
        ],
    }


@contextmanager
def keycloak(origin):
    state, prefix = preflight(os.environ)
    require(state["status"] == "ready", "Keycloak test blocked: " + state.get("reason", ""))
    env = clean_environment(os.environ)
    name = "nexus-sso-" + uuid4().hex[:12]
    secret = secrets.token_urlsafe(32)
    passwords = {role: secrets.token_urlsafe(24) for role in ("operator", "approver")}
    with tempfile.TemporaryDirectory(prefix="nexus-sso-realm-") as temporary:
        path = Path(temporary) / "nexus-realm.json"
        path.write_text(json.dumps(realm(origin, secret, passwords)))
        path.chmod(0o644)  # Container uid can read the mount; host parent remains mode 0700.
        attempted = False
        try:
            attempted = True
            code, _ = execute(
                [
                    *prefix,
                    "run",
                    "--detach",
                    "--rm",
                    "--name",
                    name,
                    "--label",
                    "nexus.sso.fixture=" + name,
                    "--publish",
                    "127.0.0.1::8080",
                    "--memory",
                    "1g",
                    "--cpus",
                    "2",
                    "--mount",
                    f"type=bind,src={path},dst=/opt/keycloak/data/import/nexus.json,readonly",
                    KEYCLOAK_IMAGE,
                    "start-dev",
                    "--import-realm",
                ],
                env,
                timeout=240,
            )
            require(code == 0, "Keycloak container did not start")
            code, output = execute([*prefix, "port", name, "8080/tcp"], env)
            require(code == 0 and output.strip().startswith("127.0.0.1:"), "NonlocalKeycloakPort")
            issuer = "http://" + output.strip() + "/realms/nexus"
            with httpx.Client(trust_env=False, timeout=2) as client:
                deadline = time.monotonic() + 120
                while time.monotonic() < deadline:
                    try:
                        result = client.get(issuer + "/.well-known/openid-configuration")
                        if result.status_code == 200 and result.json().get("issuer") == issuer:
                            break
                    except httpx.TransportError:
                        pass
                    time.sleep(0.5)
                else:
                    raise RuntimeError("Keycloak realm did not become ready")
            yield (
                {
                    "NEXUS_AUTH_MODE": "oidc",
                    "NEXUS_PROFILE": "staging",
                    "NEXUS_OIDC_ISSUER": issuer,
                    "NEXUS_OIDC_CLIENT_ID": "nexus",
                    "NEXUS_OIDC_CLIENT_SECRET": secret,
                    "NEXUS_OIDC_SESSION_SECRET": secrets.token_urlsafe(32),
                    "NEXUS_PUBLIC_ORIGIN": origin,
                    "NEXUS_OIDC_ALLOW_HTTP_LOOPBACK": "true",
                },
                passwords,
            )
        finally:
            if attempted:
                code, output = execute(
                    [
                        *prefix,
                        "inspect",
                        "--format",
                        '{{ index .Config.Labels "nexus.sso.fixture" }}',
                        name,
                    ],
                    env,
                )
                if code == 0:
                    require(output.strip() == name, "KeycloakOwnershipMismatch")
                    code, _ = execute([*prefix, "rm", "--force", name], env)
                    require(code == 0, "Owned Keycloak container cleanup failed")


def run():
    from playwright.sync_api import expect, sync_playwright

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    origin = f"http://127.0.0.1:{port}"
    with tempfile.TemporaryDirectory(prefix="nexus-sso-check-") as temporary:
        with (
            keycloak(origin) as (identity, passwords),
            browser_lab(Path(temporary), identity_environment=identity, nexus_port=port) as lab,
            sync_playwright() as runtime,
        ):
            browser = runtime.chromium.launch(headless=True, chromium_sandbox=True)
            context = browser.new_context(service_workers="block")
            page = context.new_page()
            errors = []
            page.on("pageerror", lambda error: errors.append(type(error).__name__))

            def sign_in(role):
                checkpoint("navigate_sign_in_" + role)
                page.goto(lab.origin + "/console")
                page.get_by_role("link", name="Sign in with SSO").click()
                checkpoint("provider_form_" + role)
                page.locator("#kc-login").wait_for()
                # Keycloak can show the prior account on reauthentication. Its own
                # restart-login link permits choosing another account without IdP logout.
                if page.locator("#reset-login").is_visible():
                    page.locator("#reset-login").click()
                page.locator("#username").fill(role)
                page.locator("#password").fill(passwords[role])
                checkpoint("submit_sign_in_" + role)
                page.locator("#kc-login").click()
                page.wait_for_url(lab.origin + "/console")
                checkpoint("session_role_" + role)
                expect(page.locator("#role")).to_have_text(role.capitalize())

            def session_headers():
                response = context.request.get(origin + "/api/session")
                require(response.ok, "MissingSession")
                return {"Origin": origin, "X-Nexus-CSRF": response.json()["csrf_token"]}

            def post(path, data=None, expected=200):
                response = context.request.post(
                    origin + path, data=data or {}, headers=session_headers()
                )
                require(response.status == expected, "UnexpectedAuthenticatedResponse")
                return response.json()

            def sign_out():
                checkpoint("local_sign_out")
                page.get_by_role("button", name="Sign out of NEXUS").click()
                expect(page.locator("#role")).to_have_text("Disconnected")
                require(context.request.get(origin + "/api/session").status == 401, "LogoutFailed")

            try:
                sign_in("operator")
                checkpoint("detect_incident")
                post("/api/demo/incidents", {"scenario": "memory-pressure"})
                deadline = time.monotonic() + 15
                item = None
                while time.monotonic() < deadline:
                    rows = context.request.get(origin + "/api/incidents").json()
                    if rows:
                        item = rows[0]
                        break
                    time.sleep(0.1)
                require(item is not None and item["plan"], "DetectionFailed")
                path = "/api/incidents/" + item["id"]
                approval = {"plan_id": item["plan"]["id"]}
                command = {**approval, "action": item["plan"]["action"], "dry_run": False}
                post(path + "/approve", approval, expected=403)
                sign_out()
                sign_in("approver")
                post(path + "/approve", approval)
                post(path + "/remediate", command, expected=403)
                sign_out()
                sign_in("operator")
                checkpoint("execute_approved_recovery")
                post(path + "/remediate", {**command, "dry_run": True})
                post(path + "/remediate", command)
                require(
                    context.request.get(origin + path).json()["status"] == "resolved",
                    "RecoveryFailed",
                )
                require(
                    context.request.get(origin + path + "/verification").json()["valid"],
                    "TraceFailed",
                )
                page.reload()
                expect(page.locator("#role")).to_have_text("Operator")
                require(
                    page.evaluate("localStorage.length + sessionStorage.length") == 0,
                    "BrowserStorageUsed",
                )
                sign_out()
                require(not errors, "BrowserErrors")
                return {
                    "status": "passed",
                    "provider_image": KEYCLOAK_IMAGE,
                    "checks": [
                        "code_pkce_browser_sign_in",
                        "role_denials",
                        "separate_approval",
                        "dry_run",
                        "verified_recovery",
                        "trace",
                        "reload_session",
                        "no_web_storage",
                        "local_logout",
                    ],
                    "browser": browser.version,
                    "scope": "owned loopback fixtures only",
                }
            finally:
                context.close()
                browser.close()


if __name__ == "__main__":
    try:
        result = run()
    except Exception as exc:
        # Never print provider responses, query strings, or Playwright input diagnostics.
        print(
            json.dumps({"status": "failed_or_blocked", "stage": STAGE, "error": type(exc).__name__})
        )
        raise SystemExit(1) from None
    (ROOT / "reports").mkdir(exist_ok=True)
    (ROOT / "reports/sso-smoke.json").write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result))
