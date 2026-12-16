"""A small in-process OpenID provider for tests (httpx MockTransport): discovery, JWKS, token endpoint. Ported from
platform-core (tests/identity/fake_idp.py) for P1.3.

It checks what a real provider checks at the token endpoint (client secret, redirect URI, PKCE S256 verifier,
single-use code) and signs ID tokens with its own RSA key, so the client's verification runs for real.
"""

from __future__ import annotations

import base64
import hashlib
import json
import secrets
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa

from uniops_base.clock import Clock

ISSUER = "https://idp.example.test/dex"
CLIENT_ID = "base-test"
CLIENT_SECRET = "s3cret-for-tests-only"


def new_key() -> rsa.RSAPrivateKey:
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


class FakeIdp:
    def __init__(self, clock: Clock, *, issuer: str = ISSUER, redirect_uri: str):
        self.clock = clock
        self.issuer = issuer
        self.redirect_uri = redirect_uri
        self.key = new_key()
        self.kid = "k1"
        self.codes: dict[str, dict[str, Any]] = {}
        self.discovery_issuer = issuer  # a test may change it to provoke issuer_mismatch
        self.claims_override: dict[str, Any] = {}
        self.sign_with: rsa.RSAPrivateKey | None = None

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def authorize(self, authorization_url: str, subject: str) -> tuple[str, str]:
        """What the browser and the provider's login form do: returns (code, state) for the callback."""
        q = {k: v[0] for k, v in parse_qs(urlsplit(authorization_url).query).items()}
        assert q["response_type"] == "code" and q["client_id"] == CLIENT_ID and q["redirect_uri"] == self.redirect_uri
        assert q["code_challenge_method"] == "S256" and "openid" in q["scope"].split()
        code = secrets.token_urlsafe(16)
        self.codes[code] = {"sub": subject, "nonce": q["nonce"], "challenge": q["code_challenge"]}
        return code, q["state"]

    def id_token(self, claims: dict[str, Any], *, key: rsa.RSAPrivateKey | None = None, kid: str | None = None,
                 alg: str = "RS256") -> str:
        return jwt.encode(claims, key or self.key, algorithm=alg, headers={"kid": kid or self.kid})

    def standard_claims(self, subject: str, nonce: str) -> dict[str, Any]:
        now = int(self.clock.now().timestamp())
        return {"iss": self.issuer, "sub": subject, "aud": CLIENT_ID, "iat": now, "exp": now + 300,
                "nonce": nonce, "email": f"{subject}@example.test", "email_verified": True, "name": "Test User"}

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        base = urlsplit(self.issuer).path
        if path == base + "/.well-known/openid-configuration":
            return httpx.Response(200, json={
                "issuer": self.discovery_issuer, "authorization_endpoint": self.issuer + "/auth",
                "token_endpoint": self.issuer + "/token", "jwks_uri": self.issuer + "/keys",
                "id_token_signing_alg_values_supported": ["RS256"]})
        if path == base + "/keys":
            jwk = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(self.key.public_key()))
            jwk.update(kid=self.kid, use="sig", alg="RS256")
            return httpx.Response(200, json={"keys": [jwk]})
        if path == base + "/token" and request.method == "POST":
            return self._token(request)
        return httpx.Response(404)

    def _token(self, request: httpx.Request) -> httpx.Response:
        user, _, password = base64.b64decode(request.headers["authorization"].split()[1]).decode().partition(":")
        if (user, password) != (CLIENT_ID, CLIENT_SECRET):
            return httpx.Response(401, json={"error": "invalid_client"})
        form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        grant = self.codes.pop(form.get("code", ""), None)  # single use
        if grant is None or form.get("redirect_uri") != self.redirect_uri:
            return httpx.Response(400, json={"error": "invalid_grant"})
        challenge = base64.urlsafe_b64encode(hashlib.sha256(form["code_verifier"].encode()).digest()).rstrip(b"=")
        if challenge.decode() != grant["challenge"]:
            return httpx.Response(400, json={"error": "invalid_grant"})
        claims = {**self.standard_claims(grant["sub"], grant["nonce"]), **self.claims_override}
        claims = {k: v for k, v in claims.items() if v is not None}
        return httpx.Response(200, json={"access_token": "x", "token_type": "bearer",
                                         "id_token": self.id_token(claims, key=self.sign_with)})
