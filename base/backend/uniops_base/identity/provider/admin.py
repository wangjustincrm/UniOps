"""Unlock (note §5.3, P1.1b R13): an administrator ends a person's lockout before it ends by itself.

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
from sqlalchemy import delete, select, update

from uniops_base.authorization import requires
from uniops_base.clock import clock
from uniops_base.errors import BusinessError
from uniops_base.identity.models import User
from uniops_base.identity.permissions import USERS_READ
from uniops_base.identity.provider.models import ProviderFailure, ProviderLock, ProviderUnlock
from uniops_base.identity.schemas import WithReason
from uniops_base.identity.sign_in import _event
from uniops_base.identity.sign_in_admin import SignInAdminService, _reason
from uniops_base.permissions import PermissionDefinitionContext, PermissionDefinitionProvider
from uniops_base.routes import Router

if TYPE_CHECKING:
    from uniops_base.app import ModuleDef

USERS_UNLOCK = "identity.users.unlock"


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


class UnlockService(SignInAdminService):
    async def _check(self, user: User, *, reading: bool = False) -> None:
        await self._may_act_on(user, reading=reading, self_code="user.lock_self",
                               self_message="you cannot unlock yourself: another administrator has to",
                               escalation_code="user.lock_escalation")

    async def _state(self, user: User) -> SignInLock:
        now = clock().now()
        locks = (await self.s.execute(select(ProviderLock).where(ProviderLock.key == person_key(user))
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
        reason = _reason(data.reason)
        await self._check(user)
        now = clock().now()
        ended = (await self.s.execute(
            update(ProviderLock).where(ProviderLock.key == person_key(user), ProviderLock.until > now,
                                       ProviderLock.unlocked_at.is_(None))
            .values(unlocked_at=now).returning(ProviderLock.id))).all()
        if not ended:
            raise BusinessError("user.not_locked", "this person is not locked", status_code=409)
        await self.s.execute(delete(ProviderFailure).where(ProviderFailure.key == person_key(user)))
        self.audit_reason(reason)
        self.s.add(ProviderUnlock(user_id=user.user_id, reason=reason, created_at=now))
        await self.s.flush()
        actor = self.uow.actor
        await _event("idp_account_unlocked", user_id=actor.user_id, user_name=actor.name, reason=reason,
                     target_name=user.display_name, target_user_id=str(user.user_id))
        return await self._state(user)


def unlock_router(app: Any) -> Router:
    r = Router(prefix="/identity", tags=["identity"])
    get_uow = app.get_uow

    @r.get("/users/{id}/sign-in-lock", response_model=SignInLock)
    async def sign_in_lock(id: int, u: Any = Depends(get_uow)):  # noqa: B008
        return await UnlockService(u, app).state(id)

    @r.post("/users/{id}/unlock", response_model=SignInLock)
    async def unlock(id: int, data: WithReason, u: Any = Depends(get_uow)):  # noqa: B008
        return await UnlockService(u, app).unlock(id, data)

    return r


class WithUnlock(PermissionDefinitionProvider):
    """The identity module's keys and `identity.users.unlock`, in its Users group."""

    def __init__(self, inner: PermissionDefinitionProvider) -> None:
        self.inner = inner

    def define(self, ctx: PermissionDefinitionContext) -> None:
        self.inner.define(ctx)
        ctx._add("identity", USERS_UNLOCK, "Unlock a person locked out after too many failed sign-ins",
                 parent=USERS_READ, sort=5)


def with_provider(module: ModuleDef) -> ModuleDef:
    """The identity module where the provider is hosted: with Unlock (its key and routes) and the company switch of
    the e-mailed code (IDENTITY_EMAIL_CODE, second_step.py)."""
    from uniops_base.identity.provider.second_step import EMAIL_CODE
    assert module.permissions is not None
    return replace(module, permissions=WithUnlock(module.permissions), app_routers=(*module.app_routers, unlock_router),
                   features=(*module.features, EMAIL_CODE))


__all__ = ["USERS_UNLOCK", "SignInLock", "UnlockService", "WithUnlock", "unlock_router", "with_provider"]
