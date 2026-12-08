"""PR 4 backend: the session contract the client starts from (contract §8.2, §8.6, §10).

``X-Api-Compat`` on every answer the application produces; ``X-Actor`` on every answer after the principal was
resolved (a 403 ``auth.csrf`` included) and on none before it (401, 404 ``route.not_found``, health); the tag is
stable for one actor across sessions and differs between actors; ``/app-config`` answers the actor, its
permissions and the zone, with ``private, no-cache``, an ``ETag`` and a 304 that still carries ``X-Actor``.
"""

from __future__ import annotations

import hashlib
import hmac

import httpx
import pytest

from modules.catalog.contracts import MANAGE, READ
from platform_core.http import ACTOR_HEADER, COMPAT_HEADER, ActorTags
from platform_core.identity import OidcSettings, SessionConfig
from platform_core.kernel import Actor, ActorKind
from platform_core.wiring import AppSettings

from ..conftest import db_url
from ..identity.fake_idp import CLIENT_ID, CLIENT_SECRET, ISSUER
from .test_auth import (ABSOLUTE, ADMIN_SUB, BASE, IDLE, VIEWER_SUB, client, clock, idp,  # noqa: F401 (fixtures)
                        sign_in, unsafe_headers, users)

pytestmark = pytest.mark.db
CONFIG = "/api/v1/app-config"
KEY = bytes(range(32))


def test_actor_tag_is_16_hex_of_the_hmac_of_kind_and_id():
    tags = ActorTags(KEY)
    actor = Actor(id="42", name="x", kind=ActorKind.USER)
    expected = hmac.new(KEY, b"user:42", hashlib.sha256).hexdigest()[:16]
    assert tags(actor) == expected and len(expected) == 16 and expected == expected.lower()
    assert tags(Actor(id="42", name="other name", kind=ActorKind.USER)) == expected  # no name, no session
    assert tags(Actor(id="43", name="x", kind=ActorKind.USER)) != expected
    with pytest.raises(ValueError):
        ActorTags(b"short")


async def test_compat_on_every_answer_and_actor_only_after_the_principal(client, idp):
    before = {
        "health": await client.get("/health"),
        "401": await client.get(CONFIG),
        "404 route": await client.get("/api/v1/no.such/thing"),
    }
    for name, r in before.items():
        assert r.headers.get(COMPAT_HEADER) == "1", name
        assert ACTOR_HEADER.lower() not in r.headers, name
    assert before["401"].json()["code"] == "auth.required"

    await sign_in(client, idp, ADMIN_SUB)
    ok = await client.get(CONFIG)
    tag = ok.headers[ACTOR_HEADER]
    assert ok.status_code == 200 and ok.headers[COMPAT_HEADER] == "1" and len(tag) == 16
    csrf = await client.post("/api/v1/catalog.category", json={"code": "X", "name": "y"}, headers={"Origin": BASE})
    assert (csrf.status_code, csrf.json()["code"]) == (403, "auth.csrf")
    assert csrf.headers[ACTOR_HEADER] == tag and csrf.headers[COMPAT_HEADER] == "1"
    invalid = await client.post("/api/v1/catalog.category", json={"code": "bad code", "name": "y"},
                                headers=unsafe_headers(client))
    assert invalid.status_code == 422 and invalid.headers[ACTOR_HEADER] == tag
    missing = await client.get("/api/v1/no.such/thing")  # no route: the principal never ran
    assert missing.status_code == 404 and ACTOR_HEADER.lower() not in missing.headers


async def test_one_actor_one_tag_across_sessions_and_another_actor_another(client, idp):
    await sign_in(client, idp, ADMIN_SUB)
    first = (await client.get(CONFIG)).headers[ACTOR_HEADER]
    await sign_in(client, idp, ADMIN_SUB)  # a new session for the same user
    assert (await client.get(CONFIG)).headers[ACTOR_HEADER] == first
    await sign_in(client, idp, VIEWER_SUB)
    assert (await client.get(CONFIG)).headers[ACTOR_HEADER] != first


async def test_app_config_answers_the_actor_and_revalidates_with_an_etag(client, idp):
    await sign_in(client, idp, VIEWER_SUB)
    r = await client.get(CONFIG)
    assert r.status_code == 200 and r.headers["cache-control"] == "private, no-cache"
    body = r.json()
    assert body["actor"]["kind"] == "user" and body["actor"]["displayName"] == f"N {VIEWER_SUB}"
    assert body["actor"]["onBehalfOf"] is None
    assert READ in body["permissions"] and MANAGE not in body["permissions"]
    assert body["businessZone"] == body["displayZone"] == "America/Toronto" and body["locale"] == "en"
    assert (body["features"], body["preferences"], body["preferencesVersion"], body["currencies"]) == ([], {}, 0, {})
    assert body["settings"] == {"platform.list.default_page_size": 50}
    etag = r.headers["etag"]
    again = await client.get(CONFIG, headers={"If-None-Match": etag})
    assert again.status_code == 304 and again.content == b""
    assert again.headers[ACTOR_HEADER] == r.headers[ACTOR_HEADER] and again.headers["etag"] == etag

    await sign_in(client, idp, ADMIN_SUB)  # another actor: another ETag, so the old one never matches
    other = await client.get(CONFIG, headers={"If-None-Match": etag})
    assert other.status_code == 200 and other.headers["etag"] != etag and MANAGE in other.json()["permissions"]


async def test_the_configured_key_and_epoch_are_used(engine, clock, idp):
    from devstack.app import create_dev_app
    settings = AppSettings(database_url=db_url(), base_url=BASE, sessions=SessionConfig(IDLE, ABSOLUTE), compat=7,
                           actor_tag_key=KEY,
                           oidc=OidcSettings(issuer=ISSUER, client_id=CLIENT_ID, client_secret=CLIENT_SECRET,
                                             redirect_uri=f"{BASE}/auth/callback"))
    app = create_dev_app(settings, engine=engine, clock=clock, idp_transport=idp.transport())
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=BASE) as c:
        assert (await c.get("/health")).headers[COMPAT_HEADER] == "7"
        await sign_in(c, idp, ADMIN_SUB)
        r = await c.get(CONFIG)
        expected = ActorTags(KEY)(Actor(id=r.json()["actor"]["id"], name="", kind=ActorKind.USER))
        assert r.headers[ACTOR_HEADER] == expected
