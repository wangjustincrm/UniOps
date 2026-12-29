"""Login-as (P1.1b slice 4; R11, R12, Q3, Q4, Q9): an administrator acts as a weaker person for a while, with a reason.

- Start (`POST /identity/users/{id}/impersonate {reason}`, key `identity.users.impersonate`, which counts only while
  the env-ceiling feature IDENTITY_IMPERSONATION is on): not yourself, not from inside a session, a reason, an active
  target, and every key the target holds is one you hold (R11). A session row is written (`identity_impersonations`)
  and lasts 30 minutes, never extended (Q4).
- Each request names the session in `X-Impersonation` (the dev sign-in), or, with the OIDC sign-in (P1.3), the
  sign-in session carries it (`identity_sessions.impersonation_id`: every tab; the header is then not read; an ended
  one is detached from it). `impersonation_resolver` runs after the sign-in and the network: the session must be live, yours and not
  expired, and the target active. Then the start's own rules again (#11), as held from THIS request's network: you
  still hold `identity.users.impersonate`, the target holds no key you lack, sees no rows past yours and no fields
  past yours. Those are re-read when something they read may have changed: a rights stamp (one small read of every
  identity table that gives keys, rows or levels) differs from the last check's, the request's network differs, or
  RECHECK has passed (what no row records: a rule's window opening, a feature turned off). If anything fails, the
  session is ended (`end_cause`, a security event) and the request refused with `impersonation.ended`: 403 when the
  start's rules no longer hold (REVOKED), 409 when the session was already over (`back`, `expired`, `unknown`); the
  page drops the banner on the code. Otherwise the request acts as the target, with the real person on the actor
  (`Actor.impersonator_*`): the audit trail and the audit log carry both. The real person's own state is the
  sign-in's: a deactivated person is refused before this runs, and deactivating ends their sessions (audited).
- During a session every identity write is refused, another Login-as included (R12, `impersonation.identity_write`);
  writes elsewhere run as the target (Q3). `POST /identity/impersonation/end` ("Back to my account") ends it (`back`).
- `GET /identity/impersonation/mine`: the caller's live session, also from a request that does not carry it (another
  browser tab: its banner says so and can end it, ux §7 H5); no session id in it.

Start and end are security events: a line on the `uniops_base.identity.security` logger (WARNING) and, where the app
installs one, a row in its security log (`security.record`), beside the session row.
"""
from __future__ import annotations

import logging
import uuid
from dataclasses import asdict
from datetime import timedelta
from typing import TYPE_CHECKING, Any

from fastapi import Request
from sqlalchemy import select
from sqlalchemy import text as sa_text

from uniops_base import correlation
from uniops_base.actors import Actor
from uniops_base.authorization import requires
from uniops_base.clock import clock
from uniops_base.errors import BusinessError, NotFound
from uniops_base.data_filter import CONTEXT, sync_of
from uniops_base.identity.access import PERSON_BY_ID
from uniops_base.identity.data_rules import check_login_as_rows
from uniops_base.identity.field_access import check_login_as_fields
from uniops_base.identity.models import IdentityBase, Impersonation, User
from uniops_base.identity.permissions import USERS_IMPERSONATE
from uniops_base import security
from uniops_base.security import SecurityEvent
from uniops_base.services import Service

if TYPE_CHECKING:
    from uniops_base.app import BaseApp

SESSION = timedelta(minutes=30)
RECHECK = timedelta(minutes=1)  # the longest a change no row records goes unseen (see the docstring)
# the causes that mean "no longer allowed" (403); the others say the session was already over (409)
REVOKED = frozenset({"rights_changed", "target_inactive", "rows_changed", "fields_changed"})
# identity tables that give no keys, rows or levels: not in the rights stamp (a provider's table is not either)
NOT_RIGHTS = frozenset({"identity_impersonations", "identity_external_identities", "identity_session_revocations",
                        "identity_login_states", "identity_logout_tokens_seen", "identity_sessions",
                        "identity_credentials"})
HEADER = "x-impersonation"
SAFE = {"GET", "HEAD", "OPTIONS"}
security_log = logging.getLogger("uniops_base.identity.security")
# P1.3: the sign-in session that carries a Login-as (identity_sessions.impersonation_id)
ATTACH = sa_text("UPDATE identity_sessions SET impersonation_id = :id WHERE id_hash = :h AND revoked_at IS NULL")
DETACH = sa_text("UPDATE identity_sessions SET impersonation_id = NULL WHERE impersonation_id = ANY(:ids)")


async def detach(session: Any, ids: list[uuid.UUID]) -> None:
    """Login-as sessions that ended: no sign-in session carries them any more."""
    if ids:
        await session.execute(DETACH, {"ids": ids})


async def end_login_as_of(session: Any, user_id: uuid.UUID, cause: str) -> int:
    """Every live Login-as session by or of a person, ended in the caller's transaction (deactivation)."""
    rows = (await session.execute(select(Impersonation).where(
        Impersonation.ended_at.is_(None),
        (Impersonation.actor_user_id == user_id) | (Impersonation.target_user_id == user_id)))).scalars().all()
    now = clock().now()
    for r in rows:
        r.ended_at, r.end_cause = now, cause
        _after_commit(session, "impersonation_ended", r, cause=cause)
    await detach(session, [r.id for r in rows])
    return len(rows)


def _event_of(action: str, row: Impersonation, **detail: Any) -> SecurityEvent:
    return SecurityEvent(action=action, user_id=str(row.actor_user_id), user_name=row.actor_name,
                         permission=USERS_IMPERSONATE, correlation_id=correlation.current(),
                         detail={"session_id": str(row.id), "target_user_id": str(row.target_user_id),
                                 "target_name": row.target_name, "reason": row.reason, **detail})


async def _send(e: SecurityEvent) -> None:
    security_log.warning("security event %s", asdict(e))
    await security.record(e)


async def _event(action: str, row: Impersonation, **detail: Any) -> None:
    """At once: for a change already committed (the resolver ends a session, commits, then says so)."""
    await _send(_event_of(action, row, **detail))


def _after_commit(session: Any, action: str, row: Impersonation, **detail: Any) -> None:
    """Once the unit of work's change is committed (uow.after_committed): undone, it says nothing."""
    from uniops_base.uow import after_committed
    e = _event_of(action, row, **detail)
    after_committed(session, lambda: _send(e))


def ended(cause: str | None) -> BusinessError:
    return BusinessError("impersonation.ended", "the Login-as session has ended: you are yourself again",
                         {"cause": cause}, status_code=403 if cause in REVOKED else 409)


def rights_stamp_sql() -> Any:
    """One statement, one short text: per identity table that gives keys, rows or levels, its row count and what
    changes with an edit (the versions' sum, the revocations' count, the newest created/revoked/updated time). Derived
    from the models: a table added to identity is in it unless NOT_RIGHTS names it."""
    parts = []
    for t in sorted(IdentityBase.metadata.tables.values(), key=lambda t: t.name):
        if t.name in NOT_RIGHTS or t.name.startswith("identity_provider_"):
            continue
        aggs = ["count(*)", *(f"sum({c})" for c in ("version",) if c in t.c),
                *(f"count({c})" for c in ("revoked_at",) if c in t.c),
                *(f"max({c})" for c in ("created_at", "revoked_at", "updated_at") if c in t.c)]
        parts.append(f"(SELECT concat_ws(',', {', '.join(aggs)}) FROM {t.name})")
    return sa_text("SELECT md5(concat_ws('|', " + ", ".join(parts) + "))")


async def held(app: BaseApp, session: Any, actor: Actor) -> frozenset[str]:
    """Every defined key that counts for `actor` from its request's network: the same gate as every request."""
    return frozenset([k for k in app.permissions.keys() if await app.check_permission(session, actor, k)])


def _as_target(real: Actor, row: Impersonation, person: Any) -> Actor:
    return Actor(person.user_id, person.display_name, role=person.login, network=real.network,
                 impersonator_id=real.user_id, impersonator_name=real.name,
                 impersonation={"user_id": str(real.user_id), "name": real.name, "session_id": str(row.id),
                                "expires_at": row.expires_at.isoformat()})


def impersonation_resolver(app: BaseApp):
    """The actor resolver identity's MODULE gives BaseApp: the real person, or the target of their live session."""
    identity_paths = f"{app.api_prefix}/identity/"
    end_path = f"{app.api_prefix}/identity/impersonation/end"
    stamp_sql = rights_stamp_sql()
    # per live session: (the rights stamp, the zones, when) of its last passed check, in this process. An entry older
    # than RECHECK decides nothing (it forces the full check), so each pass drops those: a session that expired, or
    # ended on another worker, leaves nothing behind for longer than RECHECK
    checked: dict[uuid.UUID, tuple[str, frozenset[str], Any]] = {}

    async def still_allowed(s: Any, real: Actor, target: Actor) -> str | None:
        """The start's rules again (R11, P1.2 §3.7, P1.4 §4.8), with the real person's own data scope."""
        if not await app.check_permission(s, real, USERS_IMPERSONATE):
            return "rights_changed"
        if extra := await held(app, s, target) - await held(app, s, real):
            security_log.warning("Login-as by %s ended: the target holds %s", real.user_id, sorted(extra))
            return "rights_changed"
        sync = sync_of(s)
        before = sync.info.get(CONTEXT)
        sync.info[CONTEXT] = await app.uow_factory.context_of(s, real)
        try:
            try:
                await check_login_as_rows(s, target)
            except BusinessError:
                return "rows_changed"
            try:
                await check_login_as_fields(s, target)
            except BusinessError:
                return "fields_changed"
        finally:
            if before is None:
                sync.info.pop(CONTEXT, None)
            else:
                sync.info[CONTEXT] = before
        return None

    async def resolve(request: Request, real: Actor) -> Actor:
        live = getattr(request.state, "sign_in_session", None)
        if live is not None:  # P1.3: Login-as rides on the session row (every tab); the header is not read
            sid = live.impersonation_id
            if sid is None or real.user_id is None:
                return real
        else:
            header = request.headers.get(HEADER, "").strip()
            if not header or real.user_id is None:
                return real
            try:
                sid = uuid.UUID(header)
            except ValueError:
                raise ended("unknown") from None
        path = request.scope.get("path", "")
        async with app.session_factory() as s:
            row = await s.get(Impersonation, sid)
            if row is None or row.actor_user_id != real.user_id or row.ended_at is not None:
                if row is not None and row.actor_user_id == real.user_id:
                    checked.pop(sid, None)
                if live is not None:  # over: this browser session no longer carries it (said once, as 409)
                    await detach(s, [sid])
                    await s.commit()
                if path == end_path:
                    return real  # ending a session that is already over: nothing to refuse
                raise ended("unknown" if row is None or row.actor_user_id != real.user_id else row.end_cause)
            now = clock().now()
            for old in [k for k, v in checked.items() if now - v[2] >= RECHECK]:
                del checked[old]
            person = (await s.execute(PERSON_BY_ID, {"uid": row.target_user_id})).first()
            target = _as_target(real, row, person) if person is not None else None
            cause = None
            if now >= row.expires_at:
                cause = "expired"
            elif target is None or not person.active:
                cause = "target_inactive"
            else:
                zones = real.network.zones if real.network is not None else frozenset()
                stamp = (await s.execute(stamp_sql)).scalar_one()
                last = checked.get(row.id)
                if last is None or last[0] != stamp or last[1] != zones or now - last[2] >= RECHECK:
                    cause = await still_allowed(s, real, target)
                    if cause is None:
                        checked[row.id] = (stamp, zones, now)
            if cause is not None:
                checked.pop(row.id, None)
                row.ended_at, row.end_cause = now, cause
                await detach(s, [row.id])
                await s.commit()
                await _event("impersonation_ended", row, cause=cause)
                raise ended(cause)
        assert target is not None
        if request.method not in SAFE and path.startswith(identity_paths) and path != end_path:
            raise BusinessError("impersonation.identity_write",
                                "during Login-as nothing in users, roles or units is changed: go back to your account",
                                status_code=403)
        return target

    resolve.checked = checked  # type: ignore[attr-defined]  # for the tests: what this process remembers
    return resolve


class ImpersonationService(Service):
    """Start, end and list Login-as sessions. `app` gives the gate for another person's keys (the target's)."""

    def __init__(self, uow: Any, app: BaseApp) -> None:
        super().__init__(uow)
        self.app = app

    async def _live(self, user_id: uuid.UUID) -> list[Impersonation]:
        now = clock().now()
        live = select(Impersonation).where(Impersonation.actor_user_id == user_id, Impersonation.ended_at.is_(None))
        rows = (await self.s.execute(live.with_for_update())).scalars().all()
        for r in rows:  # an expired one is closed as such on the way
            if r.expires_at <= now:
                r.ended_at, r.end_cause = now, "expired"
        return [r for r in rows if r.ended_at is None]

    @requires(USERS_IMPERSONATE)
    async def start(self, user_id: int, reason: str, on_session: str | None = None) -> dict[str, Any]:
        actor: Actor = self.uow.actor
        if actor.impersonator_id is not None:
            raise BusinessError("impersonation.nested", "you are already acting as someone: go back first",
                                status_code=409)
        target = await self.s.get(User, user_id)
        if target is None:
            raise NotFound("User", user_id)
        if target.user_id == actor.user_id:
            raise BusinessError("impersonation.self", "you cannot log in as yourself", status_code=403)
        if not reason.strip():
            raise BusinessError("impersonation.reason_required", "say why you log in as this person",
                                status_code=422)
        if not target.active:
            raise BusinessError("user.inactive", "this person is deactivated", status_code=409)
        if await self._live(actor.user_id):
            raise BusinessError("impersonation.nested", "you already have a Login-as session: go back first",
                                status_code=409)
        as_target = Actor(target.user_id, target.display_name, role=target.login, network=actor.network)
        stronger = await held(self.app, self.s, as_target) - await held(self.app, self.s, actor)
        if stronger:
            raise BusinessError("impersonation.escalation", "this person holds permissions you do not hold",
                                {"keys": sorted(stronger)}, status_code=403)
        await check_login_as_rows(self.s, as_target)  # and no rows past your own (P1.2 §3.7)
        await check_login_as_fields(self.s, as_target)  # and no fields past your own (P1.4 §4.8)
        now = clock().now()
        row = Impersonation(actor_user_id=actor.user_id, actor_name=actor.name, target_user_id=target.user_id,
                            target_name=target.display_name, reason=reason.strip(), started_at=now,
                            expires_at=now + SESSION, correlation_id=correlation.current())
        self.s.add(row)
        await self.s.flush()
        if on_session is not None:  # P1.3: this browser session (every tab) carries it
            await self.s.execute(ATTACH, {"id": row.id, "h": on_session})
        _after_commit(self.s, "impersonation_started", row)
        return {"session_id": row.id, "expires_at": row.expires_at, "target_name": row.target_name,
                "target_id": target.id}

    async def mine(self) -> dict[str, Any] | None:
        """The caller's live session, from any request: one that carries it (acting as the target) or not (another
        browser tab of the real person, ux §7 H5). No key, like `end`: anyone may know they are acting as someone."""
        actor: Actor = self.uow.actor
        real = actor.impersonator_id or actor.user_id
        if real is None:
            return None
        rows = await self._live(real)
        if not rows:
            return None
        row = max(rows, key=lambda r: r.started_at)
        target_id = await self.s.scalar(select(User.id).where(User.user_id == row.target_user_id))
        return {"target_id": target_id, "target_name": row.target_name, "started_at": row.started_at,
                "expires_at": row.expires_at}

    async def end(self) -> dict[str, Any]:
        """"Back to my account": ends the caller's session(s). No key: anyone may stop acting as someone else."""
        actor: Actor = self.uow.actor
        real = actor.impersonator_id or actor.user_id
        if real is None:
            return {"ended": 0}
        rows = await self._live(real)
        now = clock().now()
        for r in rows:
            r.ended_at, r.end_cause = now, "back"
            _after_commit(self.s, "impersonation_ended", r, cause="back")
        await detach(self.s, [r.id for r in rows])
        await self.s.flush()
        return {"ended": len(rows)}

    @requires(USERS_IMPERSONATE)
    async def sessions(self, limit: int = 100) -> list[Impersonation]:
        return list((await self.s.execute(select(Impersonation).order_by(Impersonation.started_at.desc())
                                          .limit(max(1, min(limit, 500))))).scalars().all())
