"""The demo hosts UniOps' own identity provider (docs/design/identity-provider.md §12) and signs in through it.

With DEMO_SIGN_IN=oidc the provider is mounted at `${DEMO_BASE_URL}/idp` (its issuer), with one client, the demo
itself: DEMO_OIDC_CLIENT_ID (default "uniops-demo"), DEMO_OIDC_CLIENT_SECRET (dev.sh makes it; the provider keeps only
its SHA-256), redirect URI `${DEMO_BASE_URL}/auth/callback`. The signing key is DEMO_IDP_KEY_FILE: an RSA private key
in PEM that dev.sh makes, mode 600, never in git, never logged. With DEMO_IDP_KEY_ENCRYPTION_KEY_FILE (dev.sh makes it:
32 random bytes in base64, mode 600) the keys rotate (provider slice 5, keys.py): they live in the database, encrypted
with it, and DEMO_IDP_KEY_FILE is the ring's first key (the tokens it signed stay good).

The demo's own sign-in (the base's OidcClient) talks to the provider in process, through the app itself: no network,
no certificate between the two (the browser still goes through https, the only way the __Host- cookies work).

DEMO_IDP_EXTRA_CLIENTS (opt-in, the conformance run only; dev.sh's `up` never sets it): more clients, as JSON
`[{"client_id", "name", "secret", "redirect_uris": [...]}]`, under the same rules as the demo's own (the secret kept
as its SHA-256, client_secret_basic, exact https redirect URIs). Anything malformed refuses to start: no client is
registered from a value that is partly wrong.

Every number of the sign-in (lockout, the provider session's times, the e-mailed code) is a setting:
DEMO_IDP_LOCK_FAILURES, DEMO_IDP_LOCK_PAIR_FAILURES, DEMO_IDP_LOCK_ADDRESS_FAILURES,
DEMO_IDP_LOCK_ADDRESS_ACCOUNTS, DEMO_IDP_LOCK_WINDOW_SECONDS, DEMO_IDP_LOCK_SECONDS,
DEMO_IDP_SESSION_IDLE_SECONDS, DEMO_IDP_SESSION_ABSOLUTE_SECONDS, DEMO_IDP_CODE_LENGTH, DEMO_IDP_CODE_SECONDS,
DEMO_IDP_CODE_TRIES, DEMO_IDP_CODE_RESEND_SECONDS, DEMO_IDP_CODE_RESENDS_PER_HOUR, and the rest of limits.py's table
(the password, the links, the keys' rotation) by the same prefix (defaults and bounds:
uniops_base/identity/provider/limits.py). A value out of bounds refuses to start; the start-up row of the security log
records the values in effect.

The second step (the e-mailed code) follows IDENTITY_EMAIL_CODE (the base's switch: dev.sh turns it on). The demo
mails nothing: with DEMO_DEV_OUTBOX=1 the codes go to the provider's dev outbox page (`${DEMO_BASE_URL}/idp/
dev-outbox`, linked from the code page). The switch on without the outbox refuses to start (there is no mailer).

Each seeded person is bound to the provider's subject for them, their `identity_users.user_id` (`seed_sign_in`), and
gets the password dev.sh wrote into .devstack/users.txt (DEMO_PASSWORDS_FILE: `login email password` per line).
"""
from __future__ import annotations

import json
from collections.abc import Mapping

import httpx

from uniops_base.identity.provider import (IdentityProvider, ProviderClient, ProviderLimits, ProviderSettings,
                                           SigningKey, secret_hash)
from uniops_base.identity.provider.keys import load_key_encryption_key

from demo_app import outbox as dev

DEFAULT_CLIENT_ID = "uniops-demo"
LIMITS_PREFIX = "DEMO_IDP_"


def base_url(env: Mapping[str, str]) -> str:
    return env["DEMO_BASE_URL"].rstrip("/")


def issuer(env: Mapping[str, str]) -> str:
    return f"{base_url(env)}/idp"


def client_id(env: Mapping[str, str]) -> str:
    return env.get("DEMO_OIDC_CLIENT_ID") or DEFAULT_CLIENT_ID


def extra_clients(env: Mapping[str, str]) -> tuple[ProviderClient, ...]:
    """DEMO_IDP_EXTRA_CLIENTS, all or nothing (a ValueError names what is wrong, never a secret)."""
    raw = env.get("DEMO_IDP_EXTRA_CLIENTS")
    if not raw:
        return ()
    try:
        items = json.loads(raw)
    except ValueError:
        raise ValueError("DEMO_IDP_EXTRA_CLIENTS is not JSON") from None
    if not isinstance(items, list) or not items:
        raise ValueError("DEMO_IDP_EXTRA_CLIENTS must be a non-empty JSON list")
    out = []
    for i, c in enumerate(items):
        if not isinstance(c, dict) or set(c) != {"client_id", "name", "secret", "redirect_uris"}:
            raise ValueError(f"DEMO_IDP_EXTRA_CLIENTS[{i}]: exactly client_id, name, secret, redirect_uris")
        if not all(isinstance(c[k], str) and c[k] for k in ("client_id", "name", "secret")) \
                or not isinstance(c["redirect_uris"], list) or not all(isinstance(u, str) for u in c["redirect_uris"]):
            raise ValueError(f"DEMO_IDP_EXTRA_CLIENTS[{i}]: client_id, name and secret are text, redirect_uris a list")
        out.append(ProviderClient(client_id=c["client_id"], name=c["name"], secret_hash=secret_hash(c["secret"]),
                                  redirect_uris=tuple(c["redirect_uris"])))  # its own checks: https, exact, …
    return tuple(out)


SIGNED_OUT_PATH = "/signed-out"  # base-ui's SIGNED_OUT_PATH: the page shows "You signed out"
BACKCHANNEL_PATH = "/auth/backchannel-logout"


def provider(env: Mapping[str, str], key: SigningKey | None = None,
             transport: httpx.AsyncBaseTransport | None = None, kek: bytes | None = None) -> IdentityProvider:
    """`key`: the tests' (else DEMO_IDP_KEY_FILE, refused unless mode 600). `transport`: how the provider's
    back-channel logout reaches the demo (in the same process: the demo's own app)."""
    demo = ProviderClient(client_id=client_id(env), name="UniOps Base demo",
                          secret_hash=secret_hash(env["DEMO_OIDC_CLIENT_SECRET"]),
                          redirect_uris=(f"{base_url(env)}/auth/callback",),
                          post_logout_redirect_uris=(f"{base_url(env)}{SIGNED_OUT_PATH}",),
                          backchannel_logout_uri=f"{base_url(env)}{BACKCHANNEL_PATH}")
    return IdentityProvider(ProviderSettings(issuer=issuer(env), clients=(demo, *extra_clients(env)),
                                             key=key or SigningKey.from_file(env["DEMO_IDP_KEY_FILE"]),
                                             limits=ProviderLimits.from_env(env, LIMITS_PREFIX),
                                             mailer=dev.DevOutbox() if dev_outbox(env) else None,
                                             outbox_url=dev.PATH if dev_outbox(env) else None,
                                             backchannel_transport=transport,
                                             key_encryption_key=kek or (
                                                 load_key_encryption_key(env["DEMO_IDP_KEY_ENCRYPTION_KEY_FILE"])
                                                 if env.get("DEMO_IDP_KEY_ENCRYPTION_KEY_FILE") else None)))


def dev_outbox(env: Mapping[str, str]) -> bool:
    """DEMO_DEV_OUTBOX=1 (DEV ONLY, dev.sh's `up`): the e-mailed code goes to the provider's outbox page, not to
    anyone's mail (note §12, Q10)."""
    return env.get("DEMO_DEV_OUTBOX") == "1"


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
