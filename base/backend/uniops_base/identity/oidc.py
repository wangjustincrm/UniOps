"""P1.3: the OpenID Connect client (authorization code + PKCE S256, `state`, `nonce`), ported from platform-core
(`platform_core/identity/oidc.py`) onto the base's errors.

Discovery is read once and must name exactly the configured issuer. The ID token is verified here: signature against
the issuer's JWKS (refetched once for an unknown `kid`), `iss`, `aud` (and `azp` when several audiences), `nonce`
(constant time), `exp` / `iat` against the base clock with a small leeway. Every refusal is `OidcError` with a short
`reason`: the reason goes to the `login_failed` security event, never to the browser. `ca_file` trusts a private CA
(the demo's HTTPS stack); the default is the system store. The provider's tokens are never kept or logged.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import secrets
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any
from urllib.parse import urlencode

import httpx
import jwt

from uniops_base.errors import BusinessError

ALGORITHMS = ("RS256", "ES256", "PS256")
LOGOUT_EVENT = "http://schemas.openid.net/event/backchannel-logout"


class OidcError(BusinessError):
    """Sign-in refused; the route turns it into a redirect to the failed page, never a body."""

    def __init__(self, reason: str) -> None:
        super().__init__("auth.login_failed", "sign-in failed", {"reason": reason}, status_code=401)
        self.reason = reason


@dataclass(frozen=True)
class OidcSettings:
    issuer: str
    client_id: str
    client_secret: str = field(repr=False)
    redirect_uri: str
    scopes: tuple[str, ...] = ("openid", "email", "profile")
    ca_file: str | None = None
    leeway: timedelta = timedelta(seconds=60)
    timeout: float = 10.0
    # where the provider sends the browser after signing out (registered with it); None: its own "signed out" page
    post_logout_redirect_uri: str | None = None
    # the oldest a back-channel logout token may be (its iat), whatever its exp says: a replay window, not forever
    logout_max_age: timedelta = timedelta(minutes=5)
    # an unknown kid fetches the issuer's keys again at most this often: the back-channel endpoint is public, so a
    # token with a random kid must not make every request a fetch (the provider publishes a next key a day before it
    # signs, so a real new key is in the set long before it is needed)
    jwks_refresh_min: timedelta = timedelta(seconds=60)
    # the keys in hand are read again once this old, and the new set replaces them: a key the provider stopped
    # publishing (dropped, or taken out at once after a theft) stops being trusted here within this time
    jwks_max_age: timedelta = timedelta(seconds=300)
    # the provider's own "change your password" page (ours: {issuer}/password/change); None: the module offers none
    password_change_url: str | None = None

    def __post_init__(self) -> None:
        if not timedelta(0) < self.jwks_refresh_min <= self.jwks_max_age:
            raise ValueError("OidcSettings: 0 < jwks_refresh_min <= jwks_max_age")


@dataclass(frozen=True)
class Claims:
    issuer: str
    subject: str
    email: str | None
    name: str | None
    sid: str | None = None  # the provider session it came from (its back-channel logout names it)


@dataclass(frozen=True)
class LogoutClaims:
    sid: str | None
    sub: str | None
    jti: str
    until: datetime  # after this the token is refused anyway: its jti need not be remembered longer


@dataclass(frozen=True)
class Pkce:
    verifier: str = field(repr=False)
    challenge: str

    @classmethod
    def new(cls) -> Pkce:
        verifier = secrets.token_urlsafe(48)  # 64 characters, inside RFC 7636's 43..128
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
        return cls(verifier, challenge)


class OidcClient:
    def __init__(self, settings: OidcSettings, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.settings = settings
        self._transport = transport
        self._metadata: dict[str, Any] | None = None
        self._jwks: jwt.PyJWKSet | None = None
        self._jwks_at: datetime | None = None
        self._jwks_lock = asyncio.Lock()

    def _http(self) -> httpx.AsyncClient:
        verify: Any = self.settings.ca_file or True
        return httpx.AsyncClient(transport=self._transport, verify=verify, timeout=self.settings.timeout,
                                 follow_redirects=False)

    async def _get_json(self, url: str) -> dict[str, Any]:
        try:
            async with self._http() as client:
                res = await client.get(url)
        except httpx.HTTPError:
            raise OidcError("idp_unreachable") from None
        if res.status_code != 200:
            raise OidcError("idp_unreachable")
        return res.json()

    async def metadata(self) -> dict[str, Any]:
        if self._metadata is None:
            doc = await self._get_json(self.settings.issuer.rstrip("/") + "/.well-known/openid-configuration")
            if doc.get("issuer") != self.settings.issuer:
                raise OidcError("issuer_mismatch")
            self._metadata = doc
        return self._metadata

    async def authorization_url(self, *, state: str, nonce: str, pkce: Pkce, prompt: str | None = None) -> str:
        """`prompt`: "login" (ask for the password even while the provider's session lives) or "none"."""
        if prompt not in (None, "login", "none"):
            raise ValueError(f"prompt {prompt!r}: only login or none")
        meta = await self.metadata()
        query = urlencode({"response_type": "code", "client_id": self.settings.client_id,
                           "redirect_uri": self.settings.redirect_uri, "scope": " ".join(self.settings.scopes),
                           "state": state, "nonce": nonce, "code_challenge": pkce.challenge,
                           "code_challenge_method": "S256", **({"prompt": prompt} if prompt else {})})
        return f"{meta['authorization_endpoint']}?{query}"

    async def exchange(self, code: str, verifier: str) -> str:
        """The ID token of the code exchange (client_secret_basic)."""
        meta = await self.metadata()
        form = {"grant_type": "authorization_code", "code": code, "redirect_uri": self.settings.redirect_uri,
                "code_verifier": verifier}
        try:
            async with self._http() as client:
                res = await client.post(meta["token_endpoint"], data=form,
                                        auth=(self.settings.client_id, self.settings.client_secret))
        except httpx.HTTPError:
            raise OidcError("idp_unreachable") from None
        if res.status_code != 200:
            raise OidcError("code_rejected")
        token = res.json().get("id_token")
        if not isinstance(token, str):
            raise OidcError("no_id_token")
        return token

    def _find(self, kid: str | None) -> Any:
        for key in self._jwks.keys if self._jwks is not None else ():
            if kid is None or key.key_id == kid:
                return key
        return None

    def _fresh(self, now: datetime) -> bool:
        """The set in hand is younger than `jwks_max_age` (a clock moved back: not fresh)."""
        at = self._jwks_at
        return at is not None and timedelta(0) <= now - at < self.settings.jwks_max_age

    async def _key(self, kid: str | None, *, now: datetime) -> Any:
        """The issuer's key for `kid`: from the set in hand while it is fresh, else from a fetch that replaces it,
        but at most one fetch per `jwks_refresh_min` (one at a time; within the cooldown an unknown kid is None
        without asking the issuer)."""
        found = self._find(kid) if self._fresh(now) else None
        if found is not None:
            return found
        async with self._jwks_lock:
            fresh = self._fresh(now)
            found = self._find(kid) if fresh else None  # another request may have fetched it meanwhile
            if found is not None:
                return found
            at = self._jwks_at
            if fresh and at is not None and now - at < self.settings.jwks_refresh_min:
                return None
            meta = await self.metadata()
            self._jwks_at, self._jwks = now, None  # a failed fetch leaves no old key trusted (and counts as one)
            try:
                self._jwks = jwt.PyJWKSet.from_dict(await self._get_json(meta["jwks_uri"]))
            except jwt.PyJWTError:
                raise OidcError("jwks_invalid") from None
            return self._find(kid)

    async def verify(self, id_token: str, *, nonce: str, now: datetime) -> Claims:
        try:
            header = jwt.get_unverified_header(id_token)
        except jwt.PyJWTError:
            raise OidcError("token_malformed") from None
        if header.get("alg") not in ALGORITHMS:
            raise OidcError("token_algorithm")
        key = await self._key(header.get("kid"), now=now)
        if key is None:
            raise OidcError("token_key_unknown")
        s = self.settings
        try:
            claims = jwt.decode(id_token, key=key, algorithms=list(ALGORITHMS), audience=s.client_id,
                                issuer=s.issuer, options={"require": ["iss", "sub", "aud", "exp", "iat"],
                                                          "verify_exp": False, "verify_iat": False,
                                                          "verify_nbf": False})
        except jwt.PyJWTError:
            raise OidcError("token_invalid") from None
        stamp, leeway = now.timestamp(), s.leeway.total_seconds()
        if not isinstance(claims["exp"], (int, float)) or claims["exp"] + leeway <= stamp:
            raise OidcError("token_expired")
        if not isinstance(claims["iat"], (int, float)) or claims["iat"] - leeway > stamp:
            raise OidcError("token_not_yet_valid")
        aud = claims["aud"]
        if isinstance(aud, list) and len(aud) > 1 and claims.get("azp") != s.client_id:
            raise OidcError("token_azp")
        got = claims.get("nonce")
        if not isinstance(got, str) or not hmac.compare_digest(got.encode(), nonce.encode()):
            raise OidcError("nonce_mismatch")
        subject = claims["sub"]
        if not isinstance(subject, str) or not subject or len(subject) > 255:
            raise OidcError("subject_invalid")
        email = claims.get("email") if claims.get("email_verified", False) is True else None
        sid = claims.get("sid")
        return Claims(issuer=s.issuer, subject=subject, email=email, name=claims.get("name"),
                      sid=sid if isinstance(sid, str) and 0 < len(sid) <= 64 else None)

    async def end_session_url(self, id_token: str | None) -> str | None:
        """The provider's sign-out for this browser (RP-Initiated Logout), with the ID token as the hint; None when
        the provider has no end_session_endpoint."""
        endpoint = (await self.metadata()).get("end_session_endpoint")
        if not isinstance(endpoint, str) or not endpoint.startswith("https://"):
            return None
        q = {"client_id": self.settings.client_id, **({"id_token_hint": id_token} if id_token else {}),
             **({"post_logout_redirect_uri": self.settings.post_logout_redirect_uri}
                if self.settings.post_logout_redirect_uri else {})}
        return f"{endpoint}{'&' if '?' in endpoint else '?'}{urlencode(q)}"

    async def verify_logout(self, token: str, *, now: datetime) -> LogoutClaims:
        """A back-channel logout token (Back-Channel Logout 1.0 §2.4, §2.6): its sid and sub (at least one) and its
        jti (the caller refuses one seen before). The signature against the issuer's keys, iss, aud, iat (not older
        than `logout_max_age`), exp and jti (both required), the logout event, and no nonce."""
        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError:
            raise OidcError("logout_token_malformed") from None
        if header.get("alg") not in ALGORITHMS:
            raise OidcError("logout_token_algorithm")
        if header.get("typ") not in (None, "logout+jwt", "application/logout+jwt"):
            raise OidcError("logout_token_type")
        key = await self._key(header.get("kid"), now=now)
        if key is None:
            raise OidcError("token_key_unknown")
        s = self.settings
        try:
            claims = jwt.decode(token, key=key, algorithms=list(ALGORITHMS), audience=s.client_id, issuer=s.issuer,
                                options={"require": ["iss", "aud", "iat", "exp", "jti"], "verify_exp": False,
                                         "verify_iat": False,
                                         "verify_nbf": False})
        except jwt.PyJWTError:
            raise OidcError("logout_token_invalid") from None
        stamp, leeway = now.timestamp(), s.leeway.total_seconds()
        if not isinstance(claims["iat"], (int, float)) or claims["iat"] - leeway > stamp:
            raise OidcError("logout_token_not_yet_valid")
        if claims["iat"] + s.logout_max_age.total_seconds() + leeway < stamp:
            raise OidcError("logout_token_too_old")
        if not isinstance(claims["exp"], (int, float)) or claims["exp"] + leeway <= stamp:
            raise OidcError("logout_token_expired")
        jti = claims["jti"]
        if not isinstance(jti, str) or not 0 < len(jti) <= 255:
            raise OidcError("logout_token_jti")
        events = claims.get("events")
        if not isinstance(events, dict) or not isinstance(events.get(LOGOUT_EVENT), dict):
            raise OidcError("logout_token_event")
        if "nonce" in claims:
            raise OidcError("logout_token_nonce")
        sid, sub = claims.get("sid"), claims.get("sub")
        sid = sid if isinstance(sid, str) and 0 < len(sid) <= 64 else None
        sub = sub if isinstance(sub, str) and 0 < len(sub) <= 255 else None
        if sid is None and sub is None:
            raise OidcError("logout_token_names_nobody")
        until = datetime.fromtimestamp(min(claims["exp"], claims["iat"] + s.logout_max_age.total_seconds()),
                                       tz=timezone.utc) + s.leeway
        return LogoutClaims(sid=sid, sub=sub, jti=jti, until=until)
