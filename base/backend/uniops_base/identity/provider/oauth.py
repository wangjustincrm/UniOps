"""Authlib's part of the provider: the code grant, the ID token and the request checks, behind FastAPI.

Authlib's hooks are synchronous, and the base's database is not. So hooks never do I/O: each reads only the request's
`HookContext`, which the endpoint fills asynchronously BEFORE calling Authlib (the client; at /token, the code it has
already claimed), and queues what must be written (`new_codes`, `new_tokens`), which the endpoint writes AFTER, before
the response leaves. This module cannot reach the database (it imports none of it: a test reads its source), and a hook
called outside a request's context raises instead of looking anything up.

What Authlib does not do our way, overridden here and pinned by tests:
- `S256Only`: Authlib requires PKCE for public clients only, and takes a missing method as "plain". Every client here
  is confidential, and PKCE is required of each, with S256.
- client authentication: `client_secret_basic` only, the secret compared in constant time over its SHA-256.
- the ID token: RS256 with the key's `kid`, 5 minutes, and `sid` (the provider session) beside `auth_time` and `amr`;
  `sub` alone of the person's claims (name and e-mail from /userinfo).
- the request and response adapters (Authlib's provider integrations are for Flask and Django only).
- Authlib's logger held at INFO: at DEBUG it writes every issued token.
"""
from __future__ import annotations

import contextvars
import hmac
import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, TypeVar
from urllib.parse import urlsplit

from authlib.oauth2 import OAuth2Request
from authlib.oauth2.rfc6749 import AuthorizationServer, ClientMixin, grants
from authlib.oauth2.rfc6749.errors import InvalidRequestError, InvalidScopeError
from authlib.oidc.core.errors import RequestNotSupportedError, RequestURINotSupportedError
from authlib.oauth2.rfc6749.requests import BasicOAuth2Payload
from authlib.oauth2.rfc6750 import BearerTokenGenerator
from authlib.oauth2.rfc7636 import CodeChallenge
from authlib.oauth2.rfc9207 import IssuerParameter
from authlib.oidc.core import UserInfo
from authlib.oidc.core.grants import OpenIDCode
from starlette.responses import JSONResponse, Response

from uniops_base.identity.provider.crypto import SigningKey, secret_matches

SCOPES = ("openid", "email", "profile")
T = TypeVar("T")
# Authlib logs every issued token in full at DEBUG ("Issue token %r to %r": the access and ID tokens). Its own level
# is held at INFO, so a deployment that turns DEBUG on never writes a token (a test checks it).
logging.getLogger("authlib").setLevel(logging.INFO)


# ── what the configuration declares ──────────────────────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class ProviderClient(ClientMixin):
    """A first-party module (§4): confidential (a secret, kept as its SHA-256), exact redirect URIs, https only."""
    client_id: str
    name: str
    secret_hash: str = field(repr=False)
    redirect_uris: tuple[str, ...]
    post_logout_redirect_uris: tuple[str, ...] = ()
    backchannel_logout_uri: str | None = None  # where the provider tells this module a session ended (§7)

    def __post_init__(self) -> None:
        if not self.client_id or not self.name:
            raise ValueError("a provider client needs an id and a name")
        h = self.secret_hash or ""
        if len(h) != 64 or any(c not in "0123456789abcdef" for c in h):
            raise ValueError(f"provider client {self.client_id}: no secret (every client is confidential: give the "
                             "hex SHA-256 of its secret)")
        if not self.redirect_uris:
            raise ValueError(f"provider client {self.client_id}: no redirect URI")
        for uri in (*self.redirect_uris, *self.post_logout_redirect_uris, *filter(None, [self.backchannel_logout_uri])):
            p = urlsplit(uri)
            if p.scheme != "https" or not p.hostname or p.fragment:
                raise ValueError(f"provider client {self.client_id}: {uri!r} is not an absolute https URI without a "
                                 "fragment")

    # Authlib's ClientMixin
    def get_client_id(self) -> str: return self.client_id
    def get_default_redirect_uri(self) -> None: return None  # never guessed: redirect_uri is required
    def get_allowed_scope(self, scope: str) -> str: return " ".join(s for s in (scope or "").split() if s in SCOPES)
    def check_redirect_uri(self, redirect_uri: str) -> bool: return redirect_uri in self.redirect_uris  # exact
    def check_client_secret(self, client_secret: str) -> bool: return secret_matches(client_secret, self.secret_hash)
    def check_endpoint_auth_method(self, method: str, endpoint: str) -> bool: return method == "client_secret_basic"
    def check_response_type(self, response_type: str) -> bool: return response_type == "code"
    def check_grant_type(self, grant_type: str) -> bool: return grant_type == "authorization_code"  # no refresh


# ── what a request's endpoint loads for the hooks, and what they queue ──────────────────────────────────────────────

@dataclass(frozen=True)
class Person:
    user_id: str
    name: str
    email: str | None


@dataclass(frozen=True)
class IssuedCode:
    """A code the endpoint has claimed (used once) before Authlib sees it."""
    code: str = field(repr=False)
    client_id: str
    person: Person
    sid: str
    redirect_uri: str
    scope: str
    nonce: str
    code_challenge: str
    code_challenge_method: str
    auth_time: int
    amr: tuple[str, ...]

    # Authlib's AuthorizationCodeMixin (OAuth 2 and OpenID)
    def get_redirect_uri(self) -> str: return self.redirect_uri
    def get_scope(self) -> str: return self.scope
    def get_nonce(self) -> str: return self.nonce
    def get_auth_time(self) -> int: return self.auth_time
    def get_acr(self) -> None: return None
    def get_amr(self) -> list[str]: return list(self.amr)
    def is_expired(self) -> bool: return False  # the claim only takes a live code


@dataclass(frozen=True)
class NewCode:
    code: str = field(repr=False)
    client_id: str
    user_id: str
    sid: str
    redirect_uri: str
    scope: str
    nonce: str
    code_challenge: str
    code_challenge_method: str


@dataclass(frozen=True)
class NewToken:
    access_token: str = field(repr=False)
    client_id: str
    user_id: str
    scope: str
    expires_in: int


@dataclass
class HookContext:
    issuer: str
    key: SigningKey
    now: int                      # the base clock, in seconds: iat, exp
    id_token_ttl: int
    access_token_ttl: int
    client: ProviderClient | None = None
    person: Person | None = None  # /authorize: the signed-in person
    sid: str | None = None
    code: IssuedCode | None = None  # /token: the claimed code
    new_codes: list[NewCode] = field(default_factory=list)
    new_tokens: list[NewToken] = field(default_factory=list)


_CTX: contextvars.ContextVar[HookContext] = contextvars.ContextVar("uniops_idp_hooks")


def hooks_context() -> HookContext:
    try:
        return _CTX.get()
    except LookupError:
        raise RuntimeError("an Authlib hook ran outside a request's context: hooks read only what the endpoint "
                           "loaded, they never look anything up") from None


def run_with(ctx: HookContext, fn: Callable[[], T]) -> T:
    token = _CTX.set(ctx)
    try:
        return fn()
    finally:
        _CTX.reset(token)


# ── Authlib, configured ─────────────────────────────────────────────────────────────────────────────────────────────

class S256Only(CodeChallenge):
    """PKCE for every client, S256 only (§3). Authlib's own extension asks it of public clients alone and reads a
    missing `code_challenge_method` as "plain": with it, a confidential client could skip PKCE. Do not register
    Authlib's `CodeChallenge` instead (tests/test_provider.py fails if anyone does)."""
    SUPPORTED_CODE_CHALLENGE_METHOD = ["S256"]
    DEFAULT_CODE_CHALLENGE_METHOD = "S256"

    def validate_code_challenge(self, grant: Any, redirect_uri: str) -> None:
        data = grant.request.payload.data
        if not data.get("code_challenge") or data.get("code_challenge_method") != "S256":
            raise InvalidRequestError("PKCE with code_challenge_method=S256 is required")
        super().validate_code_challenge(grant, redirect_uri)

    def validate_code_verifier(self, grant: Any, result: Any) -> None:
        if not grant.request.form.get("code_verifier"):
            raise InvalidRequestError("Missing 'code_verifier'")
        super().validate_code_verifier(grant, result)


class CodeGrant(grants.AuthorizationCodeGrant):
    """The code grant, with what §3 asks beyond Authlib (each error goes to the client's redirect URI, which Authlib
    has checked by then): `state` and the `openid` scope required; no `request` or `request_uri` object; no
    `response_mode` but `query`. Authlib registers it for `response_type=code` alone: implicit and hybrid requests
    find no grant and are refused."""
    TOKEN_ENDPOINT_AUTH_METHODS = ["client_secret_basic"]

    def validate_authorization_request(self) -> str:
        d = self.request.payload.data
        # A request object is refused FIRST, as soon as the redirect URI is known to be the client's: its parameters
        # (PKCE, nonce, …) may be inside it, and any other check would answer about those instead of saying
        # "request_not_supported" (found by the conformance run). An unknown client or redirect URI: Authlib's
        # checks below give the provider's own page.
        if "request" in d or "request_uri" in d:
            client = self.server.query_client(d.get("client_id") or "")
            uri = d.get("redirect_uri")
            if client is not None and uri and client.check_redirect_uri(uri):
                error = RequestNotSupportedError() if "request" in d else RequestURINotSupportedError()
                error.redirect_uri = uri  # type: ignore[attr-defined]
                raise error
        redirect_uri = super().validate_authorization_request()
        error: Exception | None = None
        if "request" in d:
            error = RequestNotSupportedError()
        elif "request_uri" in d:
            error = RequestURINotSupportedError()
        elif d.get("response_mode") not in (None, "query"):
            error = InvalidRequestError("only response_mode=query is offered")
        elif not d.get("state"):
            error = InvalidRequestError("Missing 'state'")
        elif "openid" not in (d.get("scope") or "").split():
            error = InvalidScopeError("the 'openid' scope is required")
        if error is not None:
            error.redirect_uri = redirect_uri  # type: ignore[attr-defined]
            raise error
        return redirect_uri

    def save_authorization_code(self, code: str, request: Any) -> None:
        ctx, d = hooks_context(), request.payload.data
        assert ctx.person is not None and ctx.sid is not None
        ctx.new_codes.append(NewCode(code, request.client.get_client_id(), ctx.person.user_id, ctx.sid,
                                     d["redirect_uri"], d.get("scope", ""), d.get("nonce", ""), d["code_challenge"],
                                     d["code_challenge_method"]))

    def query_authorization_code(self, code: str, client: ProviderClient) -> IssuedCode | None:
        c = hooks_context().code
        if c is None or c.client_id != client.get_client_id() or not hmac.compare_digest(c.code.encode(), code.encode()):
            return None
        return c

    def delete_authorization_code(self, authorization_code: IssuedCode) -> None:
        pass  # already used: the endpoint claimed it atomically before Authlib ran

    def authenticate_user(self, authorization_code: IssuedCode) -> Person:
        return authorization_code.person


class IdToken(OpenIDCode):
    def resolve_client_private_key(self, client: ProviderClient) -> Any: return hooks_context().key.private
    def get_client_algorithm(self, client: ProviderClient) -> str: return "RS256"
    def get_encode_header(self, client: ProviderClient) -> dict: return {"alg": "RS256", "kid": hooks_context().key.kid}

    def get_client_claims(self, client: ProviderClient) -> dict:
        ctx = hooks_context()
        return {"iss": ctx.issuer, "aud": [client.get_client_id()], "iat": ctx.now, "exp": ctx.now + ctx.id_token_ttl}

    def exists_nonce(self, nonce: str, request: Any) -> bool:
        return False  # the nonce is the client's check (it is in the ID token); required, not remembered

    def get_authorization_code_claims(self, authorization_code: IssuedCode) -> dict:
        return {**super().get_authorization_code_claims(authorization_code), "sid": authorization_code.sid}

    def generate_user_info(self, user: Person, scope: str) -> UserInfo:
        # The ID token names who signed in, nothing more: with an access token issued, the profile and email claims
        # come from /userinfo (OIDC Core 5.4; the conformance run warned when the e-mail was in the ID token). The
        # base's client reads only iss and sub from it.
        return UserInfo({"sub": user.user_id})


def user_info(user: Person, scope: str) -> UserInfo:
    """The person's claims for a scope: never a role (what someone may do stays in each module). The e-mail is an
    administrator's entry, not checked by the provider: `email_verified` is false."""
    scopes = set((scope or "").split())
    info: dict[str, Any] = {"sub": user.user_id}
    if "profile" in scopes:
        info["name"] = user.name
    if "email" in scopes and user.email:
        info.update(email=user.email, email_verified=False)
    return UserInfo(info)


class Issuer(IssuerParameter):
    def get_issuer(self) -> str: return hooks_context().issuer


class _Response(Response):
    """Authlib's extensions edit `response.location` (Flask's Response has it, Starlette's does not)."""
    @property
    def location(self) -> str | None: return self.headers.get("location")

    @location.setter
    def location(self, value: str) -> None: self.headers["location"] = value


class ProviderRequest(OAuth2Request):
    """Authlib's request, from what the endpoint read (Starlette reads a body asynchronously, Authlib does not)."""
    def __init__(self, method: str, uri: str, headers: Any, query: dict[str, str], form: dict[str, str]) -> None:
        super().__init__(method, uri, headers=headers)
        self._query, self._form = query, form
        self.payload = BasicOAuth2Payload({**query, **form})

    @property
    def args(self) -> dict[str, str]: return self._query

    @property
    def form(self) -> dict[str, str]: return self._form


class Server(AuthorizationServer):
    def query_client(self, client_id: str) -> ProviderClient | None:
        c = hooks_context().client
        return c if c is not None and c.client_id == client_id else None

    def save_token(self, token: dict, request: Any) -> None:
        hooks_context().new_tokens.append(NewToken(token["access_token"], request.client.get_client_id(),
                                                   request.user.user_id, token.get("scope", ""), token["expires_in"]))

    def send_signal(self, name: str, *args: Any, **kwargs: Any) -> None: pass
    def create_oauth2_request(self, request: ProviderRequest) -> ProviderRequest: return request
    def create_json_request(self, request: ProviderRequest) -> ProviderRequest: return request

    def handle_response(self, status: int, body: Any, headers: Any) -> Response:
        if isinstance(body, dict):
            return JSONResponse(body, status_code=status, headers=dict(headers))
        return _Response(body or b"", status_code=status, headers=dict(headers))


def build_server() -> Server:
    server = Server(scopes_supported=list(SCOPES))
    server.register_grant(CodeGrant, [IdToken(require_nonce=True), S256Only(required=True)])
    server.register_extension(Issuer())
    # the access token is for /userinfo only (5 minutes); no refresh token (no client may use that grant)
    server.register_token_generator("default", BearerTokenGenerator(
        lambda **_: _random_token(), expires_generator=lambda *_: hooks_context().access_token_ttl))
    return server


def _random_token() -> str:
    import secrets  # the standard library's (stays out of the module's namespace: `secrets` reads like ours)
    return secrets.token_urlsafe(32)
