"""Small protocol fixture, not an identity service for deployment."""

import secrets
import time
from urllib.parse import parse_qs, urlsplit

import httpx
from authlib.oauth2.rfc7636 import create_s256_code_challenge
from joserfc import jwt
from joserfc.jwk import RSAKey


class Provider:
    def __init__(self, issuer="https://identity.example/realms/nexus", key=None):
        self.issuer = issuer
        self.key = key or RSAKey.generate_key(2048, {"kid": "fixture"})
        self.codes = {}
        self.metadata_overrides = {}
        self.exchanges = 0

    def authorize(self, location, role="operator", subject=None, **overrides):
        query = parse_qs(urlsplit(location).query)
        assert query["response_type"] == ["code"]
        assert query["code_challenge_method"] == ["S256"]
        assert query["scope"] == ["openid"]
        assert query["prompt"] == ["login"]
        stamp = int(time.time())
        claims = {
            "iss": self.issuer,
            "sub": subject or role + "-subject",
            "aud": "nexus",
            "iat": stamp,
            "exp": stamp + 300,
            "nonce": query["nonce"][0],
            "nexus_roles": ["nexus-" + role],
        }
        claims.update(overrides)
        code = secrets.token_urlsafe(24)
        self.codes[code] = (claims, query["code_challenge"][0], query["redirect_uri"][0])
        return {"code": code, "state": query["state"][0]}

    def handle(self, request):
        path = request.url.path
        if path.endswith("/.well-known/openid-configuration"):
            return httpx.Response(
                200,
                json={
                    "issuer": self.issuer,
                    "authorization_endpoint": self.issuer + "/auth",
                    "token_endpoint": self.issuer + "/token",
                    "jwks_uri": self.issuer + "/certs",
                    "id_token_signing_alg_values_supported": ["RS256"],
                    **self.metadata_overrides,
                },
            )
        if path.endswith("/certs"):
            return httpx.Response(200, json={"keys": [self.key.as_dict(private=False)]})
        if path.endswith("/token"):
            self.exchanges += 1
            data = parse_qs(request.content.decode())
            record = self.codes.pop(data.get("code", [""])[0], None)
            if not record:
                return httpx.Response(400, json={"error": "invalid_grant"})
            claims, challenge, redirect = record
            assert data["grant_type"] == ["authorization_code"]
            assert create_s256_code_challenge(data["code_verifier"][0]) == challenge
            assert data["redirect_uri"] == [redirect]
            assert request.headers["authorization"].startswith("Basic ")
            return httpx.Response(
                200,
                json={
                    "id_token": jwt.encode({"alg": "RS256", "kid": "fixture"}, claims, self.key),
                    "access_token": "fixture-access-do-not-store",
                    "refresh_token": "fixture-refresh-do-not-store",
                    "token_type": "Bearer",
                    "expires_in": 300,
                },
            )
        return httpx.Response(404)
