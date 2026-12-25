"""P1.3 slice 4: an administrator's view of a person's sign-in (p1-3 §8, §10 item 4).

- **Sign-in accounts** (`identity.users.sign_in`): the (issuer, subject) provider accounts that sign this person in;
  link one, unlink one (revoked, never deleted: the rows are the history). Only a live row signs anyone in.
- **Sessions** (`identity.users.sessions`): the person's live sessions (never a cookie or its hash), and "Sign out
  everywhere": every live session revoked (`signed_out_everywhere`) and every Login-as by or of them ended, recorded as
  an audited `identity_session_revocations` row.

Every action takes a reason (kept on the row and as the audit rows' reason) and is refused:
- on your own account (`sign_in.self`): another administrator does it, as with roles;
- on a person who holds a key you lack (`sign_in.escalation`). Unlike Login-as (which acts from your own network),
  a linked account signs in from ANY network: the keys are compared across every configured zone — theirs from
  anywhere against yours from anywhere. Linking is stronger still: an account linked to a person signs in AS them
  from then on, so it is also refused for a person who sees rows or fields you do not, from any zone (P1.2 §3.7,
  P1.4 §4.8), or who is deactivated (a later reactivation would hand them over).
Reading a person's accounts or sessions (their subjects, addresses, browsers) is refused the same way for a stronger
person (`sign_in.escalation`); your own you may read.
During Login-as every identity write is refused already (the module's actor resolver).
"""
from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, Any

from fastapi import Depends
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from uniops_base.actors import Actor
from uniops_base.authorization import authorize, requires
from uniops_base.clock import clock
from uniops_base.errors import BusinessError, NotFound
from uniops_base.identity.data_rules import check_login_as_rows
from uniops_base.identity.field_access import check_login_as_fields
from uniops_base.identity.impersonation import end_login_as_of, held
from uniops_base.identity.models import ExternalIdentity, SessionRevocation, SignInSession, User
from uniops_base.identity.permissions import USERS_SESSIONS, USERS_SIGN_IN
from uniops_base.identity.schemas import (LinkAccount, LiveSignInSession, SessionRevocationRead, SignInAccount,
                                          SignInAccounts, SignInSessions, UnlinkAccount, WithReason)
from uniops_base.security import emit
from uniops_base.identity.sign_in import revoke_sessions
from uniops_base.network import RequestNetwork
from uniops_base.routes import Router
from uniops_base.services import Service

if TYPE_CHECKING:
    from uniops_base.app import BaseApp


def clean_reason(text: str) -> str:
    if not text.strip():
        raise BusinessError("sign_in.reason_required", "say why", status_code=422)
    return text.strip()


class SignInAdminService(Service):
    """`app` gives the gate for another person's keys (held), as Login-as."""

    def __init__(self, uow: Any, app: BaseApp) -> None:
        super().__init__(uow)
        self.app = app

    async def _user(self, user_id: int, *, lock: bool = False) -> User:
        user = await self.s.get(User, user_id, with_for_update=lock)
        if user is None:
            raise NotFound("User", user_id)
        return user

    async def _may_act_on(self, user: User, *, reading: bool = False, self_code: str = "sign_in.self",
                          self_message: str = "you cannot change your own sign-in: another administrator has to",
                          escalation_code: str = "sign_in.escalation") -> Actor:
        """The person as they could sign in: in every configured zone at once (every zone check is "counts from one of
        these zones", so this is the union of what they hold from anywhere). `reading`: your own is fine. The codes:
        the caller's own (Unlock says `user.lock_self` / `user.lock_escalation`, R13)."""
        actor: Actor = self.uow.actor
        everywhere = RequestNetwork(None, self.app.network.names)
        target = Actor(user.user_id, user.display_name, role=user.login, network=everywhere)
        if user.user_id == actor.user_id:
            if reading:
                return target
            raise BusinessError(self_code, self_message, status_code=403)
        stronger = (await held(self.app, self.s, target)
                    - await held(self.app, self.s, replace(actor, network=everywhere)))
        if stronger:
            raise BusinessError(escalation_code, "this person holds permissions you do not hold",
                                {"keys": sorted(stronger)}, status_code=403)
        return target

    # ── sign-in accounts ────────────────────────────────────────────────────────────────
    async def _accounts(self, user: User) -> SignInAccounts:
        rows = (await self.s.execute(select(ExternalIdentity).where(ExternalIdentity.user_id == user.user_id)
                                     .order_by(ExternalIdentity.created_at.desc(), ExternalIdentity.id.desc())))
        out = [SignInAccount(id=r.id, granted_at=r.created_at, granted_by_name=r.created_by_name,
                             revoked_at=r.revoked_at, revoked_by_name=r.revoked_by_name, issuer=r.issuer,
                             subject=r.subject, reason=r.reason, revoke_reason=r.revoke_reason)
               for r in rows.scalars()]
        return SignInAccounts(user_id=user.id, live=[a for a in out if a.revoked_at is None], history=out)

    @requires(USERS_SIGN_IN)
    async def accounts(self, user_id: int) -> SignInAccounts:
        user = await self._user(user_id)
        await self._may_act_on(user, reading=True)
        return await self._accounts(user)

    @requires(USERS_SIGN_IN)
    async def link(self, user_id: int, data: LinkAccount) -> SignInAccounts:
        user = await self._user(user_id, lock=True)
        reason = clean_reason(data.reason)
        target = await self._may_act_on(user)
        if not user.active:
            raise BusinessError("user.inactive", "this person is deactivated", status_code=409)
        await check_login_as_rows(self.s, target)  # signing in as them: no rows past your own
        await check_login_as_fields(self.s, target)  # and no fields past your own
        taken = await self.s.scalar(select(ExternalIdentity.user_id).where(
            ExternalIdentity.issuer == data.issuer, ExternalIdentity.subject == data.subject,
            ExternalIdentity.revoked_at.is_(None)))
        if taken is not None:
            raise BusinessError("sign_in.account_taken", "this account already signs in "
                                + ("this person" if taken == user.user_id else "another person"), status_code=409)
        self.audit_reason(reason)
        self.s.add(ExternalIdentity(user_id=user.user_id, issuer=data.issuer, subject=data.subject, reason=reason,
                                     created_at=clock().now()))
        try:
            await self.s.flush()
        except IntegrityError:  # linked at the same moment elsewhere: the live-unique index decides
            raise BusinessError("sign_in.account_taken", "this account already signs in another person",
                                status_code=409) from None
        # the person is who did it; the one it was done to is in the sentence (and by id in the detail)
        await emit("sign_in_account_linked", user_id=self.uow.actor.user_id, user_name=self.uow.actor.name,
                     issuer=data.issuer, target_name=user.display_name, target_user_id=str(user.user_id))
        return await self._accounts(user)

    @requires(USERS_SIGN_IN)
    async def unlink(self, user_id: int, account_id: int, data: UnlinkAccount) -> SignInAccounts:
        user = await self._user(user_id, lock=True)
        reason = clean_reason(data.reason)
        if data.sign_out:
            await authorize(self.uow, USERS_SESSIONS)  # signing out is the sessions key's: asked before anything changes
        await self._may_act_on(user)
        row = await self.s.get(ExternalIdentity, account_id, with_for_update=True)
        if row is None or row.user_id != user.user_id:
            raise NotFound("ExternalIdentity", account_id)
        if row.revoked_at is not None:
            raise BusinessError("sign_in.account_unlinked", "this account is already unlinked", status_code=409)
        self.audit_reason(reason)
        actor: Actor = self.uow.actor
        row.revoked_at, row.revoked_by, row.revoked_by_name = clock().now(), actor.user_id, actor.name
        row.revoke_reason = reason
        await self.s.flush()
        if data.sign_out:  # the sessions it may have opened: ended too, the same path as "Sign out everywhere"
            await self._sign_out(user, reason)
        await emit("sign_in_account_unlinked", user_id=actor.user_id, user_name=actor.name, issuer=row.issuer,
                     target_name=user.display_name, target_user_id=str(user.user_id))
        return await self._accounts(user)

    # ── sessions ────────────────────────────────────────────────────────────────────────
    async def _sessions(self, user: User) -> SignInSessions:
        now = clock().now()
        live = (await self.s.execute(select(SignInSession).where(
            SignInSession.user_id == user.user_id, SignInSession.revoked_at.is_(None),
            SignInSession.idle_expires_at > now, SignInSession.absolute_expires_at > now)
            .order_by(SignInSession.last_seen_at.desc()))).scalars()
        done = (await self.s.execute(select(SessionRevocation).where(SessionRevocation.user_id == user.user_id)
                                     .order_by(SessionRevocation.created_at.desc(), SessionRevocation.id.desc())))
        return SignInSessions(
            user_id=user.id,
            live=[LiveSignInSession(started_at=s.created_at, last_seen_at=s.last_seen_at,
                                    ends_at=min(s.idle_expires_at, s.absolute_expires_at), ip=s.ip,
                                    browser=s.user_agent, login_as=s.impersonation_id is not None) for s in live],
            signed_out=[SessionRevocationRead(at=r.created_at, by_name=r.created_by_name, reason=r.reason,
                                              sessions=r.sessions) for r in done.scalars()])

    @requires(USERS_SESSIONS)
    async def sessions(self, user_id: int) -> SignInSessions:
        user = await self._user(user_id)
        await self._may_act_on(user, reading=True)
        return await self._sessions(user)

    @requires(USERS_SESSIONS)
    async def sign_out_everywhere(self, user_id: int, data: WithReason) -> SignInSessions:
        user = await self._user(user_id, lock=True)
        reason = clean_reason(data.reason)
        await self._may_act_on(user)
        await self._sign_out(user, reason)
        return await self._sessions(user)

    async def _sign_out(self, user: User, reason: str) -> None:
        """Every live session revoked, every Login-as by or of the person ended, one audited revocation row."""
        self.audit_reason(reason)
        n = len((await self._sessions(user)).live)  # the live ones it ends (a timed-out row is closed too, uncounted)
        await revoke_sessions(self.s, user.user_id, "signed_out_everywhere", by=self.uow.actor,
                              target_name=user.display_name)
        await end_login_as_of(self.s, user.user_id, "signed_out")
        self.s.add(SessionRevocation(user_id=user.user_id, reason=reason, sessions=n, created_at=clock().now()))
        await self.s.flush()


def sign_in_admin_router(app: Any) -> Router:
    r = Router(prefix="/identity", tags=["identity"])
    get_uow = app.get_uow

    def svc(u: Any) -> SignInAdminService:
        return SignInAdminService(u, app)

    @r.get("/users/{id}/sign-in-accounts", response_model=SignInAccounts)
    async def accounts(id: int, u: Any = Depends(get_uow)):  # noqa: B008
        return await svc(u).accounts(id)

    @r.post("/users/{id}/sign-in-accounts", response_model=SignInAccounts)
    async def link(id: int, data: LinkAccount, u: Any = Depends(get_uow)):  # noqa: B008
        return await svc(u).link(id, data)

    @r.post("/users/{id}/sign-in-accounts/{account_id}/unlink", response_model=SignInAccounts)
    async def unlink(id: int, account_id: int, data: UnlinkAccount, u: Any = Depends(get_uow)):  # noqa: B008
        return await svc(u).unlink(id, account_id, data)

    @r.get("/users/{id}/sessions", response_model=SignInSessions)
    async def sessions(id: int, u: Any = Depends(get_uow)):  # noqa: B008
        return await svc(u).sessions(id)

    @r.post("/users/{id}/sessions/sign-out-everywhere", response_model=SignInSessions)
    async def sign_out_everywhere(id: int, data: WithReason, u: Any = Depends(get_uow)):  # noqa: B008
        return await svc(u).sign_out_everywhere(id, data)

    return r
