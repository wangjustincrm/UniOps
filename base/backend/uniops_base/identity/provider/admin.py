"""Unlock (note §5.3, P1.1b R13): an administrator ends a person's lockout before it ends by itself. And "Send a
password link" (§5.4, `identity.users.password_link`, `POST /identity/users/{id}/password-link {reason}`): see
PasswordLinkService.

Only where the provider is hosted (its tables exist there): `with_provider(identity_module)` gives the identity module
the key `identity.users.unlock` (under `identity.users.read`, so the module's zone floor holds it too) and the routes:

- `GET /identity/users/{id}/sign-in-lock`: whether the person is locked now (until when), their locks and the
  unlocks, newest first. Your own you may read; a person holding a key you lack is refused (`user.lock_escalation`).
- `POST /identity/users/{id}/unlock {reason}`: every live lock of the person ends now and their failures are
  forgotten (the count starts again). Refused on yourself (`user.lock_self`), on a person who holds a key you lack,
  from any zone (`user.lock_escalation`: unlocked, they sign in from anywhere, as a linked account does), without a
  reason (`sign_in.reason_required`), and when nothing is locked (`user.not_locked`, 409). Each Unlock is an audited
  `identity_provider_unlocks` row (who, when, why) and an `idp_account_unlocked` security event. During Login-as it is
  refused as every identity write is.

An address lock is not a person's: it ends by itself.
"""
from __future__ import annotations

from dataclasses import replace
from datetime import datetime
from typing import TYPE_CHECKING, Any

from fastapi import Depends
from pydantic import BaseModel
from sqlalchemy import delete, or_, select, update

from uniops_base.authorization import requires
from uniops_base.clock import clock
from uniops_base.errors import BusinessError
from uniops_base.identity.models import User
from uniops_base.identity.permissions import USERS_READ
from uniops_base.identity.provider.sign_in_code import PROVIDER_SIGN_IN_CODE, sign_in_code_router
from uniops_base.identity.provider.models import ProviderFailure, ProviderLock, ProviderPasswordLink, ProviderUnlock
from uniops_base.identity.schemas import WithReason
from uniops_base.security import emit, event_of, send, send_after_commit
from uniops_base.uow import after_committed
from uniops_base.identity.sign_in import digest, new_token
from uniops_base.identity.sign_in_admin import SignInAdminService, clean_reason
from uniops_base.permissions import PermissionDefinitionContext, PermissionDefinitionProvider
from uniops_base.routes import Router

if TYPE_CHECKING:
    from uniops_base.app import ModuleDef

USERS_UNLOCK = "identity.users.unlock"
USERS_PASSWORD_LINK = "identity.users.password_link"
PROVIDER_READ = "identity.provider.read"
PROVIDER_ROTATE = "identity.provider.rotate"


class LockRead(BaseModel):
    locked_at: datetime
    until: datetime
    unlocked_at: datetime | None


class UnlockRead(BaseModel):
    at: datetime
    by_name: str
    reason: str


class SignInLock(BaseModel):
    user_id: int
    locked_until: datetime | None  # None: not locked now
    locks: list[LockRead]  # newest first
    unlocks: list[UnlockRead]  # newest first


def person_key(user: User) -> str:
    return f"user:{user.user_id}"


def person_keys(model: Any, user: User) -> Any:
    """The person's own lock keys: from anywhere, and from each address (`<key>@<address>`, #5)."""
    return or_(model.key == person_key(user), model.key.like(person_key(user) + "@%"))


class UnlockService(SignInAdminService):
    async def _check(self, user: User, *, reading: bool = False) -> None:
        await self._may_act_on(user, reading=reading, self_code="user.lock_self",
                               self_message="you cannot unlock yourself: another administrator has to",
                               escalation_code="user.lock_escalation")

    async def _state(self, user: User) -> SignInLock:
        now = clock().now()
        locks = (await self.s.execute(select(ProviderLock).where(person_keys(ProviderLock, user))
                                      .order_by(ProviderLock.locked_at.desc(), ProviderLock.id.desc()))).scalars().all()
        live = [r.until for r in locks if r.until > now and r.unlocked_at is None]
        done = (await self.s.execute(select(ProviderUnlock).where(ProviderUnlock.user_id == user.user_id)
                                     .order_by(ProviderUnlock.created_at.desc(), ProviderUnlock.id.desc())))
        return SignInLock(user_id=user.id, locked_until=max(live) if live else None,
                          locks=[LockRead(locked_at=r.locked_at, until=r.until, unlocked_at=r.unlocked_at)
                                 for r in locks],
                          unlocks=[UnlockRead(at=r.created_at, by_name=r.created_by_name, reason=r.reason)
                                   for r in done.scalars()])

    @requires(USERS_UNLOCK)
    async def state(self, user_id: int) -> SignInLock:
        user = await self._user(user_id)
        await self._check(user, reading=True)
        return await self._state(user)

    @requires(USERS_UNLOCK)
    async def unlock(self, user_id: int, data: WithReason) -> SignInLock:
        user = await self._user(user_id, lock=True)
        reason = clean_reason(data.reason)
        await self._check(user)
        now = clock().now()
        ended = (await self.s.execute(
            update(ProviderLock).where(person_keys(ProviderLock, user), ProviderLock.until > now,
                                       ProviderLock.unlocked_at.is_(None))
            .values(unlocked_at=now).returning(ProviderLock.id))).all()
        if not ended:
            raise BusinessError("user.not_locked", "this person is not locked", status_code=409)
        await self.s.execute(delete(ProviderFailure).where(person_keys(ProviderFailure, user)))
        self.audit_reason(reason)
        self.s.add(ProviderUnlock(user_id=user.user_id, reason=reason, created_at=now))
        await self.s.flush()
        actor = self.uow.actor  # said once the unlock is committed
        send_after_commit(self.s, event_of("idp_account_unlocked", user_id=actor.user_id, user_name=actor.name,
                                           reason=reason, target_name=user.display_name,
                                           target_user_id=str(user.user_id)))
        return await self._state(user)


class PasswordLinkSent(BaseModel):
    user_id: int
    sent_to: str  # masked
    expires_at: datetime


class PasswordLinkService(SignInAdminService):
    """"Send a password link" (§5.4): a one-time link, by mail, for the person to set their password (a new person,
    an imported one, or a forgotten password). Refused on yourself (`user.password_link_self`), on a person who
    holds a key you lack from any zone (`user.password_link_escalation`: whoever opens the mail signs in as them),
    on a deactivated person, without an address, without a reason, and where no mail can be sent."""

    @requires(USERS_PASSWORD_LINK)
    async def send(self, user_id: int, data: WithReason) -> PasswordLinkSent:
        from uniops_base.identity.provider.endpoints import hosted_provider
        from uniops_base.identity.provider.second_step import masked
        user = await self._user(user_id, lock=True)
        reason = clean_reason(data.reason)
        await self._may_act_on(user, self_code="user.password_link_self",
                               self_message="you cannot send yourself a password link: another administrator has to",
                               escalation_code="user.password_link_escalation")
        if not user.active:
            raise BusinessError("user.inactive", "this person is deactivated", status_code=409)
        if not user.email:
            raise BusinessError("user.no_email", "this person has no e-mail address to send the link to",
                                status_code=409)
        provider = hosted_provider(self.app)
        if provider is None or provider.settings.mailer is None:
            raise BusinessError("mail.unavailable", "no mail can be sent from here: the link cannot be sent",
                                status_code=503)
        now, secret = clock().now(), new_token()
        expires = now + provider.settings.limits.password_link_ttl
        await self.s.execute(update(ProviderPasswordLink).where(
            ProviderPasswordLink.user_id == user.user_id, ProviderPasswordLink.ended_at.is_(None),
            ProviderPasswordLink.expires_at > now).values(ended_at=now, ended_cause="replaced"))
        self.audit_reason(reason)
        self.s.add(ProviderPasswordLink(user_id=user.user_id, token_hash=digest(secret), kind="admin", reason=reason,
                                        expires_at=expires, created_at=now))
        await self.s.flush()
        if not await provider.links.send(user.email, secret):  # nothing is kept: the request rolls back
            raise BusinessError("mail.not_sent", "the mail could not be sent: try again later", status_code=503)
        actor = self.uow.actor  # the mail went before the commit (a failed send is the 503 above); the event after it
        e = event_of("idp_reset_link_sent", user_id=actor.user_id, user_name=actor.name, reason=reason,
                     target_name=user.display_name, target_user_id=str(user.user_id))
        after_committed(self.s, lambda: send(e))
        return PasswordLinkSent(user_id=user.id, sent_to=masked(user.email), expires_at=expires)


class KeyRead(BaseModel):
    kid: str
    state: str  # next | current | previous | dropped
    created_at: datetime | None  # None: the one key from the configuration (no key ring)
    signs_from: datetime | None
    signs_until: datetime | None
    published_until: datetime | None
    kind: str  # first | schedule | administrator


class ClientRead(BaseModel):
    client_id: str
    name: str
    redirect_uris: list[str]
    post_logout_redirect_uris: list[str]
    backchannel_logout_uri: str | None


class ProviderRead(BaseModel):
    """The sign-in provider as the read-only screen shows it (§13 slice 5): its keys (never a private part) and its
    clients (never a secret). `rotating`: the keys live in the database and rotate (a key-encryption key is set)."""
    issuer: str
    rotating: bool
    rotate_days: int
    publish_ahead_seconds: int
    keep_seconds: int
    keys: list[KeyRead]
    clients: list[ClientRead]


class ProviderService(SignInAdminService):
    def _provider(self) -> Any:
        from uniops_base.identity.provider.endpoints import hosted_provider
        provider = hosted_provider(self.app)
        if provider is None:
            raise BusinessError("provider.not_hosted", "the sign-in provider is not hosted here", status_code=409)
        return provider

    def _read(self, provider: Any, now: datetime) -> ProviderRead:
        lim = provider.settings.limits
        if provider.keys.rotating:
            keys = [KeyRead(**vars(k)) for k in provider.keys.states(now)]
        else:
            key = provider.settings.key
            keys = [KeyRead(kid=key.kid, state="current", created_at=None, signs_from=None, signs_until=None,
                            published_until=None, kind="first")]
        return ProviderRead(
            issuer=provider.settings.issuer, rotating=provider.keys.rotating, rotate_days=lim.key_rotate_days,
            publish_ahead_seconds=int(lim.key_publish_ahead.total_seconds()),
            keep_seconds=int(lim.key_keep.total_seconds()), keys=keys,
            clients=[ClientRead(client_id=c.client_id, name=c.name, redirect_uris=list(c.redirect_uris),
                                post_logout_redirect_uris=list(c.post_logout_redirect_uris),
                                backchannel_logout_uri=c.backchannel_logout_uri)
                     for c in provider.clients.values()])

    @requires(PROVIDER_READ)
    async def read(self) -> ProviderRead:
        provider, now = self._provider(), clock().now()
        await provider.keys.fresh(now)
        return self._read(provider, now)

    @requires(PROVIDER_ROTATE)
    async def rotate(self, data: WithReason) -> ProviderRead:
        """"Rotate now": the next key, published at once; it signs after KEY_PUBLISH_AHEAD_SECONDS, as every key
        does (a client must be able to read it first). Refused while a next key is already waiting."""
        from uniops_base.identity.provider.keys import KeyPending
        provider, now = self._provider(), clock().now()
        reason = clean_reason(data.reason)
        if not provider.keys.rotating:
            raise BusinessError("provider.not_rotating", "the keys do not rotate here: no key-encryption key is set",
                                status_code=409)
        actor = self.uow.actor
        await provider.keys.fresh(now)  # a ring with no key yet gets its first one before the next
        try:
            made = await provider.keys.keep_in_order(now, rotate_now={"by": actor.user_id, "by_name": actor.name,
                                                                      "reason": reason})
        except KeyPending as e:
            raise BusinessError("provider.key_pending", "a next key is already waiting to sign",
                                {"signs_from": e.signs_from.isoformat()}, status_code=409) from None
        assert made is not None
        # at once, not after this request's commit: keep_in_order committed the key in its own transaction already
        await emit("idp_key_rotated", user_id=actor.user_id, user_name=actor.name, reason=reason, kid=made.kid,
                     until=made.signs_from.isoformat())
        return self._read(provider, now)


def unlock_router(app: Any) -> Router:
    r = Router(prefix="/identity", tags=["identity"])
    get_uow = app.get_uow

    @r.get("/users/{id}/sign-in-lock", response_model=SignInLock)
    async def sign_in_lock(id: int, u: Any = Depends(get_uow)):  # noqa: B008
        return await UnlockService(u, app).state(id)

    @r.post("/users/{id}/unlock", response_model=SignInLock)
    async def unlock(id: int, data: WithReason, u: Any = Depends(get_uow)):  # noqa: B008
        return await UnlockService(u, app).unlock(id, data)

    @r.get("/provider", response_model=ProviderRead)
    async def provider(u: Any = Depends(get_uow)):  # noqa: B008
        return await ProviderService(u, app).read()

    @r.post("/provider/keys/rotate", response_model=ProviderRead)
    async def rotate(data: WithReason, u: Any = Depends(get_uow)):  # noqa: B008
        return await ProviderService(u, app).rotate(data)

    @r.post("/users/{id}/password-link", response_model=PasswordLinkSent)
    async def password_link(id: int, data: WithReason, u: Any = Depends(get_uow)):  # noqa: B008
        return await PasswordLinkService(u, app).send(id, data)

    return r


class WithUnlock(PermissionDefinitionProvider):
    """The identity module's keys and `identity.users.unlock`, in its Users group."""

    def __init__(self, inner: PermissionDefinitionProvider) -> None:
        self.inner = inner

    def define(self, ctx: PermissionDefinitionContext) -> None:
        self.inner.define(ctx)
        ctx._add("identity", USERS_UNLOCK, "Unlock a person locked out after too many failed sign-ins",
                 parent=USERS_READ, sort=5)
        ctx._add("identity", USERS_PASSWORD_LINK, "Send a person a one-time link to set their password",
                 parent=USERS_READ, sort=6)
        ctx._add("identity", PROVIDER_READ, "View the sign-in provider's signing keys and clients",
                 parent=USERS_READ, sort=7)
        ctx._add("identity", PROVIDER_ROTATE, "Rotate the sign-in provider's signing key now",
                 parent=PROVIDER_READ, sort=8)
        ctx._add("identity", PROVIDER_SIGN_IN_CODE, "Choose who is asked for a sign-in code",
                 parent=PROVIDER_READ, sort=9)


def with_provider(module: ModuleDef) -> ModuleDef:
    """The identity module where the provider is hosted: with Unlock (its key and routes), the company switch of
    the e-mailed code (IDENTITY_EMAIL_CODE, second_step.py) with who is asked for it (sign_in_code.py) and the
    provider's migration chain."""
    from uniops_base.identity.provider.migrations import CHAIN
    from uniops_base.identity.provider.second_step import EMAIL_CODE
    assert module.permissions is not None
    return replace(module, permissions=WithUnlock(module.permissions), app_routers=(*module.app_routers, unlock_router, sign_in_code_router),
                   features=(*module.features, EMAIL_CODE), chains=(*module.chains, CHAIN))


__all__ = ["PROVIDER_READ", "PROVIDER_ROTATE", "PROVIDER_SIGN_IN_CODE", "USERS_PASSWORD_LINK", "USERS_UNLOCK", "PasswordLinkSent",
           "PasswordLinkService", "ProviderRead", "ProviderService", "SignInLock", "UnlockService", "WithUnlock",
           "unlock_router", "with_provider"]
