"""Moving today's UniOps identity into the base (docs/design/identity-migration-plan.md §5, §9): a one-way copy from
identity-api's tables (read only, never written) into `identity_*`, that can run again and again; a module's grants
move once, at the cut-over, by a separate command.

    python -m uniops_base.identity.move_from_uniops <package.module:app> people --keys <prefix.> [--apply --reason "..."]
    python -m uniops_base.identity.move_from_uniops <package.module:app> grants --keys <prefix.> [--apply --reason "..."]

`GET /api/v1/identity/move-from-uniops/{people|grants}/plan` gives the same dry run's report to a screen
(`move_router`; both identity.users.manage and identity.roles.manage; 409 `move.no_source` until the composition root
calls `use_source(app, source, keys=...)`). There is no route for an apply.

`<package.module:app>` is the application that hosts the identity provider (its database, its issuer, its limits).
`--keys` names the module's permission-key prefixes (comma-separated, each ending in "."): which grants move, and
which roles count as "moved roles". The base names no module; the application that runs the move says which.
The source is today's tables in the same database (`users`, `role_defs`, `user_roles`, `role_permissions`,
`role_permission_locks`, `company_config`), read in a READ ONLY transaction (`SqlSource`); a test gives a fake one.

Without `--apply` it is a dry run (scripts.py): the same work in one unit of work, rolled back, so the report is what
the apply would do, the after-move checks included. A refusal stops the apply whole, changing nothing; a conflict
leaves that one person as they are. One JSON report (`Report.as_dict`); people in it are named, their addresses
masked. An issue (conflicts, refusals) is a row (a person, a grant `{role, key}`, or both) with `{code, message,
keys?}`; a kept row has `{reason}`; notices are plain text.

**people** (every run): every person of `users`, active and inactive (Q1), whose address is usable:
- no usable address: skipped, "no e-mail address" (Q2); they move on a later run once they have one;
- new: `identity_users` (the same `user_id`; login = the address in lower case, never changed after), the credential
  (the bcrypt hash as it is, "must change" as it is: Q7) and the sign-in link (this provider's issuer, subject = the
  user_id), audited as "moved from identity-api";
- moved before: the name and the address follow the source; `active` only from on to off (G2: one the base
  deactivated is not turned back on, `deactivated_here`); the password only while the source's is newer (G3: one
  changed in the base is kept);
- refused: `shared_email` (any case, base03), `email_is_login` (L3), `login_taken`, `link_other_person`.

**grants** (the cut-over): every role with a grant or lock of the module's keys (L2, from the data), with those keys
and its holders among the moved people (primary or additional); PRIMARY `system_admin` holders get the base's
Administrator role instead (G1, Q3), whose keys are the application's declared starting set for it (C3: one list,
which must have every declared key of the module and of identity but the ones the application's Administrator
starting role says a move never gives (`StartingRole.move_leaves_out`), and none of those; no moved role gets those
either). Refused:
`retired_primary_role` (L1), `retired_here` (the role is retired in the base), `undeclared_key`, `no_admin_role`,
`starting_set_mismatch` (C3), `no_manager` (C2). It only adds: a grant
the base has and the source has not is kept and reported.
"""
from __future__ import annotations

import uuid
import weakref
from collections import defaultdict
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol

from fastapi import Depends
from sqlalchemy import select, text

from uniops_base import security
from uniops_base.actors import Actor
from uniops_base.auditing.decorators import audited
from uniops_base.authorization import authorize
from uniops_base.errors import BusinessError, NotFound
from uniops_base.clock import utc_now
from uniops_base.identity.access import key_sources
from uniops_base.identity.models import ExternalIdentity, Role, RolePermission, SignInCodeSetting, User, UserRole
from uniops_base.identity.permissions import ROLES_MANAGE, USERS_MANAGE
from uniops_base.routes import Router
from uniops_base.scripts import ScriptArgs, script_main
from uniops_base.starting_roles import MOVE_LEAVES_OUT

MOVER = Actor(user_id=None, name="moved from identity-api")
REASON = "moved from identity-api"
ADMIN_ROLE = "admin"
PRIMARY_ADMIN = "system_admin"  # today's code: its PRIMARY holders pass every check (packages/authz)
PROVIDER_ROTATE = "identity.provider.rotate"
# G5: what the move never gives is the application's to declare, on its Administrator's starting role
# (StartingRole.move_leaves_out; unset: starting_roles.MOVE_LEAVES_OUT = Login-as and rotating the signing key). The
# starting set must leave them out too, or "Apply the starting set" would undo the move (C3).
LOGIN_MAX = 100  # identity_users.login
_BCRYPT = ("$2a$", "$2b$", "$2y$")


class MoveRefused(Exception):
    """The command cannot run at all (no provider here, no reason for an apply, no key prefixes, a wrong command)."""


def key_prefixes(value: Iterable[str] | str | None) -> tuple[str, ...]:
    """The module's key prefixes, each ending in "." (at least one)."""
    items = value.split(",") if isinstance(value, str) else list(value or ())
    out = tuple(sorted({p.strip() for p in items if p.strip()}))
    if not out or any(not p.endswith(".") or p.startswith("identity.") or p.count(".") != 1 for p in out):
        raise MoveRefused("--keys needs the module's key prefixes, each like 'name.' (not identity.)")
    return out


# ── the source: today's identity tables ─────────────────────────────────────────────────────────────────────────

@dataclass(frozen=True)
class SourcePerson:
    user_id: uuid.UUID
    email: str | None
    full_name: str
    role: str  # the PRIMARY role
    active: bool
    password_hash: str
    must_change: bool
    password_changed_at: datetime | None
    ask_code: bool  # users.mfa_enabled


@dataclass(frozen=True)
class SourceRole:
    code: str
    label: str
    active: bool


@dataclass(frozen=True)
class Snapshot:
    people: tuple[SourcePerson, ...]
    roles: dict[str, SourceRole]
    additional: tuple[tuple[uuid.UUID, str], ...]  # user_roles
    grants: frozenset[tuple[str, str]]             # role_permissions ∪ role_permission_locks
    company_code: bool | None = None               # company_config.mfa_enabled (None: no row, i.e. everyone)
    company_expiry_days: int | None = None         # company_config.password_expiry_days (None: never)


class UniOpsSource(Protocol):
    async def snapshot(self) -> Snapshot: ...


_PEOPLE = text("""SELECT id, email, full_name, role, is_active, hashed_password, must_change_password,
    password_changed_at, mfa_enabled FROM users ORDER BY id""")
_ROLES = text("SELECT code, label, is_active FROM role_defs")
_ADDITIONAL = text("SELECT user_id, role_code FROM user_roles")
_GRANTS = text("SELECT role_code, permission_key FROM role_permissions")
_LOCKS = text("SELECT role_code, permission_key FROM role_permission_locks")
_COMPANY = text("SELECT mfa_enabled, password_expiry_days FROM company_config LIMIT 1")
_EXISTS = text("SELECT to_regclass(:t) IS NOT NULL")


class SqlSource:
    """identity-api's tables as they are today, read in one READ ONLY transaction (nothing can be written)."""

    def __init__(self, engine: Any) -> None:
        self.engine = engine

    async def snapshot(self) -> Snapshot:
        async with self.engine.connect() as c:
            await c.execute(text("SET TRANSACTION READ ONLY"))
            try:
                people = tuple(SourcePerson(r[0], r[1], r[2] or "", r[3] or "", bool(r[4]), r[5] or "", bool(r[6]),
                                            r[7], bool(r[8])) for r in (await c.execute(_PEOPLE)).all())
                roles = {r[0]: SourceRole(r[0], r[1], bool(r[2])) for r in (await c.execute(_ROLES)).all()}
                additional = tuple((r[0], r[1]) for r in (await c.execute(_ADDITIONAL)).all())
                grants = {(r[0], r[1]) for r in (await c.execute(_GRANTS)).all()}
                if (await c.execute(_EXISTS, {"t": "role_permission_locks"})).scalar():
                    grants |= {(r[0], r[1]) for r in (await c.execute(_LOCKS)).all()}
                code = days = None
                if (await c.execute(_EXISTS, {"t": "company_config"})).scalar():
                    row = (await c.execute(_COMPANY)).first()
                    if row is not None:
                        code, days = bool(row[0]), row[1]
            finally:
                await c.rollback()
        return Snapshot(people, roles, additional, frozenset(grants), code, days)


# ── the report ──────────────────────────────────────────────────────────────────────────────────────────────────

def masked(email: str | None) -> str | None:
    if not email:
        return None
    name, _, domain = email.partition("@")
    return f"{name[:1]}…@{domain}" if domain else "…"


def person(user_id: Any, name: str, email: str | None = None, **more: Any) -> dict[str, Any]:
    return {"user_id": str(user_id), "name": name, "email": masked(email), **more}


def issue(row: dict[str, Any], code: str, message: str, keys: Iterable[str] | None = None) -> dict[str, Any]:
    out = {**row, "code": code, "message": message}
    if keys is not None:
        out["keys"] = sorted(keys)
    return out


@dataclass
class Report:
    command: str
    applied: bool = False
    settings: dict[str, Any] = field(default_factory=dict)
    create: list[dict[str, Any]] = field(default_factory=list)
    update: list[dict[str, Any]] = field(default_factory=list)
    skip: list[dict[str, Any]] = field(default_factory=list)
    kept: list[dict[str, Any]] = field(default_factory=list)       # a row + {reason}
    conflicts: list[dict[str, Any]] = field(default_factory=list)  # a row + {code, message, keys?}: left as it is
    refusals: list[dict[str, Any]] = field(default_factory=list)   # the same shape: any one stops the apply whole
    notices: list[str] = field(default_factory=list)
    unchanged: int = 0

    def as_dict(self) -> dict[str, Any]:
        out = {k: getattr(self, k) for k in ("command", "applied", "settings", "create", "update", "skip", "kept",
                                             "conflicts", "refusals", "notices", "unchanged")}
        out["counts"] = {k: len(getattr(self, k)) for k in ("create", "update", "skip", "kept", "conflicts",
                                                            "refusals")}
        return out


def usable_address(email: str | None) -> tuple[str | None, str | None]:
    """(the address, trimmed; or None) and why not."""
    e = (email or "").strip()
    if not e or "@" not in e:
        return None, "no e-mail address"
    if len(e) > LOGIN_MAX:
        return None, f"address longer than {LOGIN_MAX} characters"
    return e, None


def is_bcrypt(h: str) -> bool:
    return len(h) == 60 and h.startswith(_BCRYPT)


def moving_key(key: str, prefixes: tuple[str, ...]) -> bool:
    return key.startswith(prefixes)


def moved_role_holders(snap: Snapshot, prefixes: tuple[str, ...]) -> set[uuid.UUID]:
    """Who holds a role with one of the module's keys today (primary whatever its state, additional only active: as
    packages/authz counts them)."""
    codes = {c for c, k in snap.grants if moving_key(k, prefixes)}
    out = {p.user_id for p in snap.people if p.role in codes}
    return out | {u for u, c in snap.additional if c in codes and snap.roles.get(c, SourceRole(c, c, False)).active}


# ── people ──────────────────────────────────────────────────────────────────────────────────────────────────────

def _settings(provider: Any, snap: Snapshot, stored: SignInCodeSetting | None) -> dict[str, Any]:
    """L4: the server's settings beside today's."""
    return {"issuer": provider.settings.issuer,
            "email_code": {"server": provider.second_step.on(), "mailer": provider.settings.mailer is not None,
                           "company_today": snap.company_code,
                           "mode_now": stored.mode if stored is not None else None,
                           "mode_after": "per_user" if snap.company_code is False else "everyone"},
            "password_expiry_days": {"server": provider.settings.limits.password_expiry_days,
                                     "company_today": snap.company_expiry_days}}


async def move_people(app: Any, source: UniOpsSource, *, keys: Iterable[str] | str, apply: bool = False,
                      reason: str = "") -> Report:
    from uniops_base.identity.provider.endpoints import hosted_provider
    from uniops_base.identity.provider.models import Credential
    prefixes = key_prefixes(keys)
    provider = hosted_provider(app)
    if provider is None:
        raise MoveRefused("this application does not host the identity provider")
    if apply and not reason.strip():
        raise MoveRefused("an apply needs --reason")
    snap = await source.snapshot()
    issuer, now = provider.settings.issuer, utc_now()
    report = Report("people")
    why = f"{REASON}: {reason.strip()}" if reason.strip() else REASON
    async with app.uow_factory(MOVER, reason=why) as uow:
        s = uow.session
        stored = await s.get(SignInCodeSetting, 1)
        report.settings = _settings(provider, snap, stored)
        base = {u.user_id: u for u in (await s.scalars(select(User))).all()}
        creds = {c.user_id: c for c in (await s.scalars(select(Credential))).all()}
        links = {e.subject: e.user_id for e in (await s.scalars(select(ExternalIdentity).where(
            ExternalIdentity.issuer == issuer, ExternalIdentity.revoked_at.is_(None)))).all()}
        holders = moved_role_holders(snap, prefixes)

        moving: list[tuple[SourcePerson, str]] = []
        for p in snap.people:
            e, why_not = usable_address(p.email)
            if e is None:
                report.skip.append(person(p.user_id, p.full_name, p.email, reason=why_not,
                                          holds_moved_role=p.user_id in holders))
                continue
            moving.append((p, e))
        source_ids = {p.user_id for p, _ in moving}
        # who would have which login and address after the run (the base's own people as they are)
        login_of = {u.user_id: u.login.lower() for u in base.values()}
        email_of = {u.user_id: (u.email or "").strip().lower() for u in base.values() if (u.email or "").strip()}
        for p, e in moving:
            login_of.setdefault(p.user_id, e.lower())
            email_of[p.user_id] = e.lower()
        by_login: dict[str, list[uuid.UUID]] = defaultdict(list)
        by_email: dict[str, list[uuid.UUID]] = defaultdict(list)
        for uid, login in login_of.items():
            by_login[login].append(uid)
        for uid, addr in email_of.items():
            by_email[addr].append(uid)
        src_of = {p.user_id: (p, e) for p, e in moving}

        def named(uid: uuid.UUID) -> dict[str, Any]:
            if uid in src_of:
                p, e = src_of[uid]
                return person(uid, p.full_name.strip() or e, e, login=login_of[uid])
            return person(uid, base[uid].display_name, base[uid].email, login=base[uid].login)

        shared: set[uuid.UUID] = set()
        for uids in by_email.values():
            if len(uids) > 1 and source_ids & set(uids):
                shared |= set(uids)
                report.refusals += [issue(named(u), "shared_email", "this address is shared by more than one person "
                                          "(any case)") for u in sorted(uids)]
        for uids in by_login.values():  # one address shared is said once, as shared_email
            if len(uids) > 1 and source_ids & set(uids) and not set(uids) <= shared:
                report.refusals += [issue(named(u), "login_taken", "this login is another person's too (any case)")
                                    for u in sorted(uids)]
        for p, e in moving:
            if [u for u in by_login.get(e.lower(), []) if u != p.user_id and email_of.get(u) != e.lower()]:
                report.refusals.append(issue(named(p.user_id), "email_is_login", "this address is another person's "
                                             "login"))
            if links.get(str(p.user_id), p.user_id) != p.user_id:
                report.refusals.append(issue(named(p.user_id), "link_other_person", "the sign-in link at this "
                                             "provider names another person"))

        # A dry run (the plan screen) and a refused apply write nothing: no row of identity_* is locked, so a
        # sign-in or an edit running meanwhile never waits on the report. Everything below is said from the reads.
        write = apply and not report.refusals
        for p, e in moving:
            name = p.full_name.strip() or e
            had = base.get(p.user_id)
            entry = named(p.user_id)
            changes: dict[str, Any] = {}
            if had is None:
                if not p.full_name.strip():
                    report.notices.append(f"{p.user_id}: no name in the source; the address is used as the name")
                if write:
                    s.add(User(user_id=p.user_id, login=e.lower(), display_name=name, email=e, active=p.active,
                               ask_sign_in_code=p.ask_code))
                changes["created"] = {"active": p.active, "ask_sign_in_code": p.ask_code}
            else:
                if had.display_name != name:
                    changes["display_name"] = [had.display_name, name]
                if (had.email or "") != e:
                    changes["email"] = [masked(had.email), masked(e)]
                if had.active and not p.active:
                    changes["active"] = [True, False]
                elif not had.active and p.active:  # G2: only off from the source
                    report.conflicts.append(issue(entry, "deactivated_here", "deactivated in the base: not turned "
                                                  "back on"))
                if write and "display_name" in changes:
                    had.display_name = name
                if write and "email" in changes:
                    had.email = e
                if write and "active" in changes:
                    had.active = False
            if write:
                await s.flush()
            # the password (G3): never over one changed in the base
            cred = creds.get(p.user_id)
            if not is_bcrypt(p.password_hash):
                if cred is None:
                    report.notices.append(f"{p.user_id}: the stored password is not bcrypt: moved without one "
                                          "(send a password link)")
            elif cred is None:
                if write:
                    s.add(Credential(user_id=p.user_id, password_hash=p.password_hash, must_change=p.must_change,
                                     changed_at=p.password_changed_at or now))
                changes["password"] = "copied"
            elif cred.password_hash != p.password_hash or cred.must_change != p.must_change:
                if p.password_changed_at is not None and cred.changed_at < p.password_changed_at:
                    if write:
                        cred.password_hash, cred.must_change = p.password_hash, p.must_change
                        cred.changed_at = p.password_changed_at
                    changes["password"] = "copied (changed in the source)"
                elif p.password_changed_at is None:
                    report.kept.append({**entry, "reason": "password kept: the source has no change date"})
                else:
                    report.kept.append({**entry, "reason": "password kept: changed in the base"})
            if str(p.user_id) not in links:
                if write:
                    s.add(ExternalIdentity(user_id=p.user_id, issuer=issuer, subject=str(p.user_id), reason=REASON,
                                           created_at=now))
                links[str(p.user_id)] = p.user_id
                changes["sign_in_link"] = "added"
            if had is None:
                report.create.append({**entry, "changes": changes})
            elif changes:
                report.update.append({**entry, "changes": changes})
            else:
                report.unchanged += 1
        for uid in sorted(set(base) - {p.user_id for p in snap.people}):
            report.notices.append(f"{uid}: in the base only: left as it is")
        mode = report.settings["email_code"]["mode_after"]
        if stored is None and mode != "everyone":  # no row reads as everyone: written only when it differs, once
            if write:  # (since base05 every database has the row: this branch is for one made before it)
                s.add(SignInCodeSetting(id=1, mode=mode))
        elif stored is not None and stored.mode != mode:
            report.notices.append(f"sign-in code mode is {stored.mode} in the base and {mode} in the source: kept")
        if not write:
            return report  # nothing was written: the unit ends without a commit
        await s.flush()
        await uow.commit()
    report.applied = True
    await security.emit("identity_moved", user_name=MOVER.name, command="people", reason=reason.strip(),
                        **report.as_dict()["counts"])
    return report


# ── grants: the cut-over ────────────────────────────────────────────────────────────────────────────────────────

WITH_ADDRESS = text("SELECT user_id FROM identity_users WHERE active AND email IS NOT NULL AND trim(email) <> ''")


async def someone_with_an_address_holds(session: Any, key: str) -> bool:
    """C2: whether an active person with an e-mail address holds `key` (by identity's own key sources)."""
    for (uid,) in (await session.execute(WITH_ADDRESS)).all():
        if any(r.key == key for r in await key_sources(session, uid)):
            return True
    return False


def left_out(app: Any) -> frozenset[str]:
    """The keys a move never gives: what the application's Administrator starting role declares (the default when it
    declares none, or has no such role)."""
    start = app.starting_roles.get(ADMIN_ROLE)
    return start.leaves_out() if start is not None else frozenset(MOVE_LEAVES_OUT)


async def someone_could_manage_roles(session: Any, roles: dict[str, Any], after: dict[str, set[str]],
                                    assign: list[tuple[str, Any]]) -> bool:
    """C2 from reads only: whether an active person with an address would hold identity.roles.manage once the move's
    planned rows are in (it only adds: today's holders keep it). Today's sources by identity's own key sources, plus
    a planned role assignment, plus a planned key on a role the person holds today (directly or through a unit). A
    role held only through a unit and with no live key today is not seen: the dry run may then say no_manager where
    the apply would not (it checks again on what it wrote)."""
    gains = {r.id for c, r in roles.items() if r is not None and ROLES_MANAGE in after.get(c, set())}
    for code, user in assign:
        if ROLES_MANAGE in after.get(code, set()) and user.active and (user.email or "").strip():
            return True
    for (uid,) in (await session.execute(WITH_ADDRESS)).all():
        rows = await key_sources(session, uid)
        if any(r.key == ROLES_MANAGE for r in rows):
            return True
        if gains:
            direct = set((await session.execute(text(
                "SELECT ur.role_ref FROM identity_user_roles ur JOIN identity_users u ON u.id = ur.user_ref "
                "WHERE u.user_id = :uid AND ur.revoked_at IS NULL"), {"uid": uid})).scalars().all())
            if gains & ({r.role_id for r in rows if r.role_id is not None} | direct):
                return True
    return False


def admin_keys(app: Any, prefixes: tuple[str, ...]) -> tuple[tuple[str, ...], list[dict[str, Any]]]:
    """(the moved Administrator's keys = the declared starting set of the admin role, what is wrong with it: C3)."""
    declared = set(app.permissions.keys())
    start = app.starting_roles.get(ADMIN_ROLE)
    row = {"role": ADMIN_ROLE, "key": None}
    if start is None:
        return (), [issue(row, "starting_set_mismatch", f"the application declares no starting set for its "
                          f"{ADMIN_ROLE!r} role")]
    out = left_out(app)
    keys = set(start.keys)
    wanted = {k for k in declared if k.startswith((*prefixes, "identity."))} - out
    problems = []
    if wanted - keys:
        problems.append(issue(row, "starting_set_mismatch", "the starting set lacks keys the move gives",
                              wanted - keys))
    if keys & out:
        problems.append(issue(row, "starting_set_mismatch", "the starting set gives keys the move leaves out: Apply "
                              "the starting set would undo the move", keys & out))
    return tuple(sorted(keys - out)), problems


async def move_grants(app: Any, source: UniOpsSource, *, keys: Iterable[str] | str, apply: bool = False,
                      reason: str = "") -> Report:
    prefixes = key_prefixes(keys)
    if apply and not reason.strip():
        raise MoveRefused("an apply needs --reason")
    snap = await source.snapshot()
    report = Report("grants")
    why = f"{REASON} (cut-over): {reason.strip()}" if reason.strip() else f"{REASON} (cut-over)"
    declared = set(app.permissions.keys())
    keys_of: dict[str, set[str]] = defaultdict(set)
    for code, key in snap.grants:
        if moving_key(key, prefixes):
            keys_of[code].add(key)
    for code, ks in sorted(keys_of.items()):
        for k in sorted(ks - declared):
            report.refusals.append(issue({"role": code, "key": k}, "undeclared_key", "no module of this application "
                                         "declares this key"))
    start_keys, problems = admin_keys(app, prefixes)
    report.refusals += problems
    names = {p.user_id: p for p in snap.people}

    def who(uid: uuid.UUID, role: str) -> dict[str, Any]:
        p = names.get(uid)
        return {"role": role, "key": None, **person(uid, p.full_name if p else "?", p.email if p else None)}

    # who holds what today: primary roles count whatever their state (packages/authz), additional ones only active
    holders: dict[str, set[uuid.UUID]] = defaultdict(set)
    for p in snap.people:
        if p.role == PRIMARY_ADMIN:
            holders[ADMIN_ROLE].add(p.user_id)  # G1: the Administrator, every key
        elif p.role in keys_of:
            if not snap.roles.get(p.role, SourceRole(p.role, p.role, False)).active:  # L1
                report.refusals.append(issue(who(p.user_id, p.role), "retired_primary_role", "a retired primary role "
                                             "holds these keys today: they would be lost", keys_of[p.role]))
                continue
            holders[p.role].add(p.user_id)
    for uid, code in snap.additional:
        if code in keys_of:
            if snap.roles.get(code, SourceRole(code, code, False)).active:
                holders[code].add(uid)
            else:
                report.notices.append(f"{uid}: the additional role {code!r} is retired: it grants nothing today, "
                                      "not moved")

    out = left_out(app)
    for code, ks in sorted(keys_of.items()):
        if ks & out:
            report.notices.append(f"{code}: {sorted(ks & out)} not moved: the application's move never gives them")
    async with app.uow_factory(MOVER, reason=why) as uow:
        s = uow.session
        # the plan, from reads only: a dry run (the plan screen) and a refused apply write nothing, so no row of
        # identity_* is locked while the report is made
        moved = {u.user_id: u for u in (await s.scalars(select(User))).all()}
        roles: dict[str, Role | None] = {}  # None: made by the apply
        adds: dict[str, list[str]] = {}
        after: dict[str, set[str]] = {}
        # system_admin itself moves as a role only for its ADDITIONAL holders (G1): its own rows, no short-circuit
        for code in sorted({ADMIN_ROLE} | {c for c in keys_of if c != PRIMARY_ADMIN or holders.get(PRIMARY_ADMIN)}):
            role = await s.scalar(select(Role).where(Role.key == code))
            want = (set(start_keys) if code == ADMIN_ROLE else keys_of[code]) - out
            if role is None and code == ADMIN_ROLE:
                report.refusals.append(issue({"role": code, "key": None}, "no_admin_role", "no Administrator "
                                             "role in the base (the application's seed makes it)"))
                continue
            if role is not None and not role.active:
                report.refusals.append(issue({"role": code, "key": None}, "retired_here", "this role is retired in "
                                             "the base: a retired role is never brought back"))
                continue
            roles[code] = role
            live = set() if role is None else set((await s.execute(select(RolePermission.permission_key).where(
                RolePermission.role_ref == role.id, RolePermission.revoked_at.is_(None)))).scalars().all())
            adds[code] = sorted((want & declared) - live)
            after[code] = live | set(adds[code])
            report.create += [{"role": code, "key": k} for k in adds[code]]
            for k in sorted(k for k in live - want if moving_key(k, prefixes)):
                report.kept.append({"role": code, "key": k, "reason": "the base gives it and the source does not"})
        assign: list[tuple[str, User]] = []
        for code, uids in sorted(holders.items()):
            if code not in roles:
                continue
            role = roles[code]
            for uid in sorted(uids):
                user = moved.get(uid)
                if user is None:
                    report.skip.append({**who(uid, code), "reason": "not moved (no e-mail address)"})
                    continue
                held = role is not None and (await s.execute(select(UserRole.id).where(
                    UserRole.user_ref == user.id, UserRole.role_ref == role.id,
                    UserRole.revoked_at.is_(None)))).first() is not None
                if held:
                    report.unchanged += 1
                else:
                    assign.append((code, user))
                    report.create.append(who(uid, code))
        if not await someone_could_manage_roles(s, roles, after, assign):  # C2, as the move would leave it
            report.refusals.append(issue({}, "no_manager", "after the move no active person with an e-mail address "
                                         "could manage roles", [ROLES_MANAGE]))
        if report.refusals or not apply:
            return report  # nothing was written: the unit ends without a commit
        for code, role in roles.items():
            if role is None:
                src = snap.roles.get(code)
                role = roles[code] = Role(key=code, label=src.label if src else code, description=REASON)
                s.add(role)
                await s.flush()
            for k in adds[code]:
                s.add(RolePermission(role_ref=role.id, permission_key=k))
        for code, user in assign:
            s.add(UserRole(user_ref=user.id, role_ref=roles[code].id))
        await s.flush()
        if not await someone_with_an_address_holds(s, ROLES_MANAGE):  # C2 again, on what was written
            report.refusals.append(issue({}, "no_manager", "after the move no active person with an e-mail address "
                                         "could manage roles", [ROLES_MANAGE]))
            return report
        await uow.commit()
    report.applied = True
    await security.emit("identity_moved", user_name=MOVER.name, command="grants", reason=reason.strip(),
                        **report.as_dict()["counts"])
    return report


# ── the dry run over HTTP, for the report screen: never an apply ────────────────────────────────────────────────

_SOURCES: weakref.WeakKeyDictionary[Any, tuple[UniOpsSource, tuple[str, ...]]] = weakref.WeakKeyDictionary()


def use_source(app: Any, source: UniOpsSource | None, *, keys: Iterable[str] | str = ()) -> None:
    """Where this application's report screen reads today's identity from, and its module's key prefixes (the
    composition root sets them; a test, a fake). None: no source, and the screen says so (409 move.no_source)."""
    if source is None:
        _SOURCES.pop(app, None)
    else:
        _SOURCES[app] = (source, key_prefixes(keys))


def move_router(app: Any) -> Router:
    """GET /identity/move-from-uniops/{people|grants}/plan: the dry run's report (the same JSON as the command), for
    whom holds both identity.users.manage and identity.roles.manage. Always kept in the audit log (that it was read,
    never the rows). The apply is the command's alone, on the server: there is no route for it."""
    r = Router(prefix="/identity/move-from-uniops", tags=["identity"])

    @r.get("/{command}/plan")
    @audited
    async def move_plan(command: str, u: Any = Depends(app.get_uow)):  # noqa: B008
        await authorize(u, USERS_MANAGE)  # the keys first: a caller without them learns nothing, not even a 404
        await authorize(u, ROLES_MANAGE)
        if command not in COMMANDS:
            raise NotFound("move plan", command, "Only people and grants have a plan.")
        configured = _SOURCES.get(app)
        if configured is None:
            raise BusinessError("move.no_source", "No source configured: this server does not read today's identity "
                                "tables.", status_code=409)
        source, keys = configured
        try:
            report = await COMMANDS[command](app, source, keys=keys)
        except MoveRefused as e:
            raise BusinessError("move.refused", str(e), status_code=409) from None
        return report.as_dict()

    return r


# ── the command ─────────────────────────────────────────────────────────────────────────────────────────────────

COMMANDS = {"people": move_people, "grants": move_grants}


def main(argv: list[str] | None = None) -> int:
    from uniops_base.identity.break_glass import load_app

    async def run(args: ScriptArgs) -> dict[str, Any]:
        if len(args.positional) != 2 or args.positional[1] not in COMMANDS:
            raise MoveRefused("usage: <package.module:app> people|grants --keys <prefix.> [--apply --reason ...]")
        prefixes = key_prefixes(args.value("keys"))
        app = load_app(args.positional[0])
        try:
            report = await COMMANDS[args.positional[1]](app, SqlSource(app.engine), keys=prefixes, apply=args.apply,
                                                        reason=args.value("reason") or "")
            return report.as_dict()
        finally:
            await app.engine.dispose()

    return script_main(run, takes_values=("reason", "keys"), argv=argv)


if __name__ == "__main__":
    main()
