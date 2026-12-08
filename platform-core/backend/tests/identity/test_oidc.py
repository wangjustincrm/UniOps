"""PR 3a: OidcClient verification against a fake provider (no database)."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import jwt
import pytest

from platform_core.identity import OidcClient, OidcError, OidcSettings, Pkce
from platform_core.kernel import FixedClock

from .fake_idp import CLIENT_ID, CLIENT_SECRET, ISSUER, FakeIdp, new_key

REDIRECT = "https://app.example.test/auth/callback"
NOW = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)


@pytest.fixture
def idp() -> FakeIdp:
    return FakeIdp(FixedClock(NOW, "UTC"), redirect_uri=REDIRECT)


def client(idp: FakeIdp) -> OidcClient:
    return OidcClient(OidcSettings(issuer=ISSUER, client_id=CLIENT_ID, client_secret=CLIENT_SECRET,
                                   redirect_uri=REDIRECT), transport=idp.transport())


async def reason(coro) -> str:
    with pytest.raises(OidcError) as e:
        await coro
    assert e.value.code == "auth.login_failed"
    return e.value.reason


async def test_code_flow_with_pkce_returns_the_verified_claims(idp):
    c, pkce = client(idp), Pkce.new()
    url = await c.authorization_url(state="st", nonce="n-1", pkce=pkce)
    code, state = idp.authorize(url, "subject-1")
    assert state == "st"
    claims = await c.verify(await c.exchange(code, pkce.verifier), nonce="n-1", now=NOW)
    assert (claims.issuer, claims.subject, claims.email) == (ISSUER, "subject-1", "subject-1@example.test")


async def test_a_wrong_verifier_or_a_reused_code_is_rejected(idp):
    c, pkce = client(idp), Pkce.new()
    code, _ = idp.authorize(await c.authorization_url(state="s", nonce="n", pkce=pkce), "sub")
    assert await reason(c.exchange(code, Pkce.new().verifier)) == "code_rejected"
    code, _ = idp.authorize(await c.authorization_url(state="s", nonce="n", pkce=pkce), "sub")
    await c.exchange(code, pkce.verifier)
    assert await reason(c.exchange(code, pkce.verifier)) == "code_rejected"


@pytest.mark.parametrize(("change", "expected"), [
    ({"aud": "someone-else"}, "token_invalid"),
    ({"iss": "https://evil.example.test"}, "token_invalid"),
    ({"exp": int((NOW - timedelta(minutes=5)).timestamp())}, "token_expired"),
    ({"iat": int((NOW + timedelta(minutes=5)).timestamp())}, "token_not_yet_valid"),
    ({"nonce": "other"}, "nonce_mismatch"),
    ({"nonce": None}, "nonce_mismatch"),
    ({"aud": [CLIENT_ID, "other"]}, "token_azp"),
])
async def test_claim_checks(idp, change, expected):
    claims = {**idp.standard_claims("sub", "n"), **change}
    token = idp.id_token({k: v for k, v in claims.items() if v is not None})
    assert await reason(client(idp).verify(token, nonce="n", now=NOW)) == expected


async def test_signature_kid_and_algorithm_checks(idp):
    c, claims = client(idp), idp.standard_claims("sub", "n")
    assert await reason(c.verify(idp.id_token(claims, key=new_key()), nonce="n", now=NOW)) == "token_invalid"
    assert await reason(c.verify(idp.id_token(claims, kid="unknown"), nonce="n", now=NOW)) == "token_key_unknown"
    assert await reason(c.verify(jwt.encode(claims, "k" * 32, algorithm="HS256", headers={"kid": "k1"}),
                                 nonce="n", now=NOW)) == "token_algorithm"
    assert await reason(c.verify(jwt.encode(claims, None, algorithm="none"), nonce="n", now=NOW)) == "token_algorithm"
    assert await reason(c.verify("not.a.token", nonce="n", now=NOW)) == "token_malformed"


async def test_discovery_must_name_exactly_the_configured_issuer(idp):
    idp.discovery_issuer = ISSUER + "/"
    assert await reason(client(idp).authorization_url(state="s", nonce="n", pkce=Pkce.new())) == "issuer_mismatch"


async def test_an_unverified_email_is_not_returned(idp):
    token = idp.id_token({**idp.standard_claims("sub", "n"), "email_verified": False})
    assert (await client(idp).verify(token, nonce="n", now=NOW)).email is None
