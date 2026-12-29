"""The provider's signing keys and their rotation (docs/design/identity-provider.md §8, identity/provider/keys.py).
Every refusal has its admission beside it."""
from __future__ import annotations

import asyncio
import base64
import dataclasses
import logging
import os
from contextlib import asynccontextmanager
from datetime import timedelta

import pytest
import pytest_asyncio
import sqlalchemy as sa

from uniops_base.identity.provider import ProviderLimits, crypto
from uniops_base.identity.provider.crypto import SigningKeyError
from uniops_base.identity.provider.keys import KeyRing, _open, load_key_encryption_key
from uniops_base.identity.provider.models import ProviderKey
from tests.test_identity import identity_tables  # noqa: F401 — the fixture
from tests.test_logout import AFTER
from tests.test_provider import BASE, CALLBACK, CLIENT_ID, KEY, T0, client, code_for, events, make_stack, submit, token

KEK = os.urandom(32)
DAY = timedelta(days=1)


@asynccontextmanager
async def ring_stack(**settings):
    async with make_stack(clients=(client(post_logout_redirect_uris=(AFTER,)),), key_encryption_key=KEK,
                          **settings) as st:
        yield st


@pytest_asyncio.fixture
async def stack(identity_tables, clean, monkeypatch):  # noqa: F811
    monkeypatch.setattr(crypto, "BCRYPT_ROUNDS", 4)
    async with ring_stack() as st:
        yield st


async def jwks(http) -> list[str]:
    return [k["kid"] for k in (await http.get("/idp/jwks")).json()["keys"]]


async def id_token(http) -> str:
    code, verifier = await code_for(http)
    return (await token(http, code, verifier)).json()["id_token"]


def kid_of(tok: str) -> str:
    import json
    head = tok.split(".")[0]
    return json.loads(base64.urlsafe_b64decode(head + "=" * (-len(head) % 4)))["kid"]


async def rotated(st) -> str:
    """Through a scheduled rotation: the next key published (day 89), then signing (day 90 + 1 h). Its kid."""
    async with st.browser() as http:
        await jwks(http)
    st.clock.set(T0 + timedelta(days=89, minutes=1))
    async with st.browser() as http:
        new = (await jwks(http))[-1]
    st.clock.set(T0 + timedelta(days=90, hours=1))
    async with st.browser() as http:
        await jwks(http)
    return new


async def rows(st) -> list[ProviderKey]:
    async with st.app.session_factory() as s:
        return list((await s.execute(sa.select(ProviderKey).order_by(ProviderKey.signs_from))).scalars())


async def test_the_ring_starts_with_the_configured_key_so_its_tokens_stay_good(stack, caplog):
    caplog.set_level(logging.DEBUG)
    async with stack.browser() as http:
        assert await jwks(http) == [KEY.kid]
        assert kid_of(await id_token(http)) == KEY.kid
    [row] = await rows(stack)
    assert (row.kid, row.kind, row.created_by_name) == (KEY.kid, "first", "SYSTEM")
    assert b"PRIVATE KEY" not in row.private_enc and "d" not in row.public_jwk  # sealed; the public part only
    assert _open(KEK, row.kid, row.private_enc).kid == KEY.kid
    with pytest.raises(SigningKeyError) as e:  # deny: another key-encryption key opens nothing
        _open(os.urandom(32), row.kid, row.private_enc)
    assert "PRIVATE" not in str(e.value)
    assert "'reason': 'first'" in events(caplog, "idp_key_created")[0]


async def test_the_next_key_is_published_a_day_before_it_signs_then_signs_and_the_old_one_stays(stack, caplog):
    caplog.set_level(logging.DEBUG)
    async with stack.browser() as http:
        assert await jwks(http) == [KEY.kid]
    stack.clock.advance(timedelta(days=89) - timedelta(minutes=1))
    async with stack.browser() as http:
        assert await jwks(http) == [KEY.kid]  # deny: not yet
    stack.clock.advance(timedelta(minutes=2))
    async with stack.browser() as http:
        published = await jwks(http)
        assert len(published) == 2 and published[0] == KEY.kid  # admit: the next key, published
        new = published[1]
        assert kid_of(await id_token(http)) == KEY.kid  # the current one still signs
    assert "'reason': 'schedule'" in events(caplog, "idp_key_created")[-1]
    stack.clock.advance(DAY)  # day 90: the new key signs, the old one is still published
    async with stack.browser() as http:
        assert kid_of(await id_token(http)) == new
        assert await jwks(http) == [KEY.kid, new]
    stack.clock.advance(2 * DAY)  # KEY_KEEP_SECONDS after it stopped: dropped
    async with stack.browser() as http:
        assert await jwks(http) == [new]
    old = (await rows(stack))[0]
    assert old.private_enc is None and old.dropped_at is not None and old.public_jwk["kid"] == KEY.kid
    assert events(caplog, "idp_key_dropped")


async def test_the_base_client_signs_in_across_a_rotation(stack):
    async def sign_in() -> int:
        async with stack.browser() as http:
            r = await http.get("/auth/login", params={"return_to": "/contacts"})
            r = await http.get(r.headers["location"])
            r = await submit(http, await http.get(r.headers["location"]), "cal", "cal-pass-1")
            assert r.headers["location"].startswith(CALLBACK)
            await http.get(r.headers["location"])
            return (await http.get("/api/v1/me")).status_code
    assert await sign_in() == 200  # the client reads the first key
    await rotated(stack)
    assert await sign_in() == 200  # a token with a kid it has not seen: it reads /jwks again


async def test_a_hint_signed_before_the_rotation_is_good_until_its_key_is_dropped_then_the_person_is_asked(stack):
    """A module whose sessions outlive KEY_KEEP holds a hint under a dropped key: it proves nothing, so it counts as
    no hint (the question), not as a forgery (400). A bad signature under a key still published stays a 400."""
    async with stack.browser() as http:
        hint = await id_token(http)
    await rotated(stack)
    out = {"id_token_hint": hint, "client_id": CLIENT_ID, "post_logout_redirect_uri": AFTER}
    async with stack.browser() as http:
        r = await http.get("/idp/end_session", params=out)
        assert r.status_code == 302 and r.headers["location"] == AFTER  # admit: the previous key is still published
    stack.clock.advance(2 * DAY)
    async with stack.browser() as http:
        await jwks(http)  # the ring drops it
        fresh = await id_token(http)  # signed in again in this browser (a provider session to end)
        r = await http.get("/idp/end_session", params=out)
        assert r.status_code == 200 and "Sign out of UniOps?" in r.text  # its key is gone: asked, as without a hint
        head, body, sig = fresh.split(".")
        forged = f"{head}.{body}.{sig[:-4]}{'AAAA' if sig[-4:] != 'AAAA' else 'BBBB'}"
        r = await http.get("/idp/end_session", params={**out, "id_token_hint": forged})
        assert r.status_code == 400  # deny: a known key, a bad signature
        r = await http.get("/idp/end_session", params={**out, "id_token_hint": "not.a-hint.at-all"})
        assert r.status_code == 400  # deny: garbled


async def test_logout_tokens_are_signed_with_the_current_key(stack):
    new = await rotated(stack)
    assert kid_of(stack.provider.logout.token("demo", "sid-1", "sub-1", stack.clock.now())) == new


async def test_two_processes_make_one_first_key(identity_tables, clean, monkeypatch):  # noqa: F811
    monkeypatch.setattr(crypto, "BCRYPT_ROUNDS", 4)
    from uniops_base.identity.provider import keys as keys_module
    made = keys_module._new_pem

    def slow() -> bytes:  # the key takes a while to make: every process has looked by then
        import time
        time.sleep(0.3)
        return made()
    monkeypatch.setattr(keys_module, "_new_pem", slow)
    async with make_stack(key=None, key_encryption_key=KEK) as st:  # each would make its own (a new key each)
        rings = [KeyRing(st.provider) for _ in range(3)]
        await asyncio.gather(*(r.keep_in_order(T0) for r in rings))
        assert len(await rows(st)) == 1
        assert len({r.current(T0).kid for r in rings}) == 1


async def test_a_ring_without_the_configured_key_makes_its_own(identity_tables, clean, monkeypatch):  # noqa: F811
    monkeypatch.setattr(crypto, "BCRYPT_ROUNDS", 4)
    async with make_stack(key=None, key_encryption_key=KEK) as st:
        async with st.browser() as http:
            [kid] = await jwks(http)
        assert kid != KEY.kid and kid_of(await _token(st)) == kid


async def _token(st) -> str:
    async with st.browser() as http:
        return await id_token(http)


def test_the_key_encryption_key_file(tmp_path):
    p = tmp_path / "kek"
    p.write_text(base64.urlsafe_b64encode(KEK).decode())
    p.chmod(0o644)
    with pytest.raises(SigningKeyError, match="chmod 600"):  # deny: readable by others
        load_key_encryption_key(str(p))
    p.chmod(0o600)
    assert load_key_encryption_key(str(p)) == KEK  # admit
    p.write_text(base64.b64encode(b"short").decode())
    with pytest.raises(SigningKeyError) as e:
        load_key_encryption_key(str(p))
    assert "c2hvcnQ" not in str(e.value)  # never the value


def test_the_key_numbers_hold_together():
    with pytest.raises(ValueError, match="KEY_KEEP_SECONDS must be at least SESSION_ABSOLUTE_SECONDS"):
        ProviderLimits(key_keep=timedelta(hours=11))
    with pytest.raises(ValueError, match="KEY_CACHE_SECONDS must be shorter"):
        ProviderLimits(key_publish_ahead=timedelta(seconds=300), key_cache=timedelta(seconds=300))
    ProviderLimits(key_keep=timedelta(hours=12))  # admit


def test_no_key_and_no_ring_is_refused():
    from uniops_base.identity.provider import ProviderSettings
    from tests.test_provider import ISSUER
    with pytest.raises(ValueError, match="signing key"):
        ProviderSettings(issuer=ISSUER, clients=(client(),))
    assert dataclasses.replace  # (imported for symmetry with the other tests)
    assert BASE


# ── the administrator's screen and "Rotate now" ─────────────────────────────────────────────────────────────────

@asynccontextmanager
async def admin_stack(kek=KEK):
    from httpx import ASGITransport, AsyncClient

    from uniops_base.actors import SYSTEM_ACTOR
    from uniops_base.clock import FixedClock, use_clock
    from uniops_base.identity.models import IdentityBase
    from uniops_base.identity.provider import PROVIDER_READ, PROVIDER_ROTATE, IdentityProvider, ProviderSettings
    from uniops_base.identity.seed import ensure_role, ensure_user
    from tests.test_identity import admin_keys
    from tests.test_network_zones import build
    from tests.test_provider import ISSUER
    from tests.test_unlock import MODULES
    clock = FixedClock(T0)
    use_clock(clock)
    a = build(modules=MODULES)
    provider = IdentityProvider(ProviderSettings(issuer=ISSUER, clients=(client(),), key=KEY, key_encryption_key=kek))
    provider.bind(a)
    async with a.engine.begin() as c:
        for t in reversed(IdentityBase.metadata.sorted_tables):
            await c.execute(t.delete())
    async with a.uow_factory(SYSTEM_ACTOR) as uow:
        s, d = uow.session, a.permissions
        await ensure_role(s, d, "admin", admin_keys(d), system=True)
        await ensure_role(s, d, "viewer", ["identity.users.read", PROVIDER_READ])
        await ensure_role(s, d, "rotator", ["identity.users.read", PROVIDER_READ, PROVIDER_ROTATE])
        await ensure_user(s, "ava", "Ava Admin", roles=["admin"])
        await ensure_user(s, "vic", "Vic Viewer", roles=["viewer"])
        await ensure_user(s, "rob", "Rob Rotator", roles=["rotator"])
        await uow.commit()
    api = a.create()
    provider.mount(api)
    try:
        async with AsyncClient(transport=ASGITransport(app=api, raise_app_exceptions=False), base_url=BASE) as http:
            yield http, clock
    finally:
        use_clock(None)
        await a.engine.dispose()


async def test_the_screen_shows_keys_and_clients_never_a_secret(identity_tables, clean):  # noqa: F811
    from tests.test_network_zones import P, who
    async with admin_stack() as (http, _):
        r = await http.get(f"{P}/identity/provider", headers=who("vic"))
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["rotating"] and body["rotate_days"] == 90 and body["keep_seconds"] == 172800
        assert [(k["kid"], k["state"], k["kind"]) for k in body["keys"]] == [(KEY.kid, "current", "first")]
        assert body["clients"][0]["client_id"] == "demo" and "secret" not in r.text and "private" not in r.text
        assert (await http.get(f"{P}/identity/provider", headers=who("vic", at="203.0.113.9"))).status_code == 403


async def test_rotate_now_needs_its_key_and_a_reason_and_waits_a_day_to_sign(identity_tables, clean, caplog):  # noqa: F811
    from tests.test_network_zones import P, who
    caplog.set_level(logging.DEBUG)
    async with admin_stack() as (http, clock):
        url = f"{P}/identity/provider/keys/rotate"
        assert (await http.post(url, json={"reason": "x"}, headers=who("vic"))).status_code == 403  # deny: read only
        r = await http.post(url, json={"reason": " "}, headers=who("rob"))
        assert r.status_code == 422 and r.json()["error"]["code"] == "sign_in.reason_required"
        r = await http.post(url, json={"reason": "a laptop with the backup was lost"}, headers=who("rob"))  # admit
        assert r.status_code == 200, r.text
        keys = r.json()["keys"]
        assert [k["state"] for k in keys] == ["next", "current"] and keys[0]["kind"] == "administrator"
        assert keys[0]["signs_from"].startswith((T0 + DAY).isoformat()[:19])
        r = await http.post(url, json={"reason": "again"}, headers=who("rob"))
        assert r.status_code == 409 and r.json()["error"]["code"] == "provider.key_pending"  # deny: one waits already
        [line] = events(caplog, "idp_key_rotated")
        assert "Rob Rotator" in line and "a laptop with the backup was lost" in line
        clock.advance(DAY)
        states = [k["state"] for k in (await http.get(f"{P}/identity/provider", headers=who("vic"))).json()["keys"]]
        assert states == ["current", "previous"]


async def test_rotate_now_is_refused_without_a_ring(identity_tables, clean):  # noqa: F811
    from tests.test_network_zones import P, who
    async with admin_stack(kek=None) as (http, _):
        r = await http.post(f"{P}/identity/provider/keys/rotate", json={"reason": "x"}, headers=who("rob"))
        assert r.status_code == 409 and r.json()["error"]["code"] == "provider.not_rotating"
        r = await http.get(f"{P}/identity/provider", headers=who("vic"))
        assert r.status_code == 200 and not r.json()["rotating"] and r.json()["keys"][0]["kid"] == KEY.kid


async def test_left_rotate_now_is_said_at_once_because_its_key_is_committed_on_its_own(identity_tables, clean,  # noqa: F811
                                                                                       caplog, monkeypatch):
    """The key is written and committed in keep_in_order's own transaction, before the event: a request that fails
    after it still has the new key, so the event says what is true (it is not waiting for the request's commit)."""
    from uniops_base.identity.provider import admin
    from tests.test_network_zones import P, who
    caplog.set_level(logging.DEBUG)

    def later_step_fails(self, provider, now):  # noqa: ARG001
        raise RuntimeError("a later step of the request failed")
    async with admin_stack() as (http, _):
        monkeypatch.setattr(admin.ProviderService, "_read", later_step_fails)
        r = await http.post(f"{P}/identity/provider/keys/rotate", json={"reason": "lost laptop"}, headers=who("rob"))
        assert r.status_code == 500
        monkeypatch.undo()
        keys = (await http.get(f"{P}/identity/provider", headers=who("rob"))).json()["keys"]
        assert [k["state"] for k in keys] == ["next", "current"]  # the key was kept: its own commit
        assert len(events(caplog, "idp_key_rotated")) == 1  # so it is said
