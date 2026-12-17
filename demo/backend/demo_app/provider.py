"""The demo hosts UniOps' own identity provider (docs/design/identity-provider.md §12) and signs in through it.

With DEMO_SIGN_IN=oidc the provider is mounted at `${DEMO_BASE_URL}/idp` (its issuer), with one client, the demo
itself: DEMO_OIDC_CLIENT_ID (default "uniops-demo"), DEMO_OIDC_CLIENT_SECRET (dev.sh makes it; the provider keeps only
its SHA-256), redirect URI `${DEMO_BASE_URL}/auth/callback`. The signing key is DEMO_IDP_KEY_FILE: an RSA private key
in PEM that dev.sh makes, mode 600, never in git, never logged.

The demo's own sign-in (the base's OidcClient) talks to the provider in process, through the app itself: no network,
no certificate between the two (the browser still goes through https, the only way the __Host- cookies work).

Each seeded person is bound to the provider's subject for them, their `identity_users.user_id` (`seed_sign_in`), and
gets the password dev.sh wrote into .devstack/users.txt (DEMO_PASSWORDS_FILE: `login email password` per line).
"""
from __future__ import annotations

from collections.abc import Mapping

import httpx

from uniops_base.identity.provider import IdentityProvider, ProviderClient, ProviderSettings, SigningKey, secret_hash

DEFAULT_CLIENT_ID = "uniops-demo"


def base_url(env: Mapping[str, str]) -> str:
    return env["DEMO_BASE_URL"].rstrip("/")


def issuer(env: Mapping[str, str]) -> str:
    return f"{base_url(env)}/idp"


def client_id(env: Mapping[str, str]) -> str:
    return env.get("DEMO_OIDC_CLIENT_ID") or DEFAULT_CLIENT_ID


def provider(env: Mapping[str, str], key: SigningKey | None = None) -> IdentityProvider:
    """`key`: the tests' (else DEMO_IDP_KEY_FILE, refused unless mode 600)."""
    demo = ProviderClient(client_id=client_id(env), name="UniOps Base demo",
                          secret_hash=secret_hash(env["DEMO_OIDC_CLIENT_SECRET"]),
                          redirect_uris=(f"{base_url(env)}/auth/callback",))
    return IdentityProvider(ProviderSettings(issuer=issuer(env), clients=(demo,),
                                             key=key or SigningKey.from_file(env["DEMO_IDP_KEY_FILE"])))


class InProcess(httpx.AsyncBaseTransport):
    """The sign-in's way to the provider: the app's own ASGI application, set once it is created."""

    def __init__(self) -> None:
        self.api = None

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if self.api is None:
            raise RuntimeError("the demo's provider is not mounted yet")
        return await httpx.ASGITransport(app=self.api).handle_async_request(request)


def read_passwords(path: str) -> dict[str, str]:
    """`login email password` per line (dev.sh's users.txt); blank lines skipped."""
    out: dict[str, str] = {}
    with open(path, encoding="utf-8") as f:
        for line in f:
            parts = line.split()
            if parts:
                if len(parts) != 3:
                    raise ValueError(f"{path}: a line is not 'login email password'")
                out[parts[0]] = parts[2]
    return out
