"""Authz hub — matrix / defs / user roles / my effective permissions."""
import logging
import uuid

from fastapi import APIRouter, Header, HTTPException
from pydantic import BaseModel
from sqlalchemy import delete, or_, select, text

from app.core.deps import CurrentUserPayload, SessionDep
from app.models.audit import AuditLog
from app.models.authz import (PermissionDef, RoleDef, RolePermission,
                              RolePermissionLock, UserRole)
from app.models.user import User
from app.services import approval_client

_log = logging.getLogger(__name__)

router = APIRouter(tags=["authz"])

# Granting the EPMS "Vendor Master" permission must also grant the mdm-layer
# key that actually gates vendor create/update, so one Access Control checkbox
# works end to end. See
# docs/superpowers/specs/2026-08-01-vendor-master-authz-coupling-design.md
COUPLED_PERMISSIONS: dict[str, str] = {"vendor_master": "mdm.vendor.write"}


def _require_admin(user: dict) -> uuid.UUID:
    if user.get("role") != "system_admin":
        raise HTTPException(status_code=403, detail="system_admin only")
    return uuid.UUID(user["sub"])


async def _load(db):
    roles = (await db.execute(select(RoleDef).order_by(RoleDef.sort))).scalars().all()
    perms = (await db.execute(select(PermissionDef).order_by(PermissionDef.sort))).scalars().all()
    granted = {(r.role_code, r.permission_key)
               for r in (await db.execute(select(RolePermission))).scalars().all()}
    locks = {(l.role_code, l.permission_key)
             for l in (await db.execute(select(RolePermissionLock))).scalars().all()}
    return roles, perms, granted, locks


def _matrix(roles, perms, granted, locks) -> dict:
    return {r.code: {p.key: ((r.code, p.key) in granted or (r.code, p.key) in locks)
                     for p in perms}
            for r in roles}


@router.get("/authz/matrix")
async def get_matrix(db: SessionDep, _: CurrentUserPayload) -> dict:
    return _matrix(*await _load(db))


class MatrixPatch(BaseModel):
    changes: dict[str, dict[str, bool]]


async def _apply_grant(db, role: str, key: str, val: bool, actor: uuid.UUID) -> None:
    if val:
        await db.execute(text(
            "INSERT INTO role_permissions(role_code,permission_key,updated_by) "
            "VALUES (:r,:k,:u) ON CONFLICT (role_code,permission_key) "
            "DO UPDATE SET updated_by=:u, updated_at=now()"),
            {"r": role, "k": key, "u": str(actor)})
    else:
        await db.execute(delete(RolePermission).where(
            RolePermission.role_code == role,
            RolePermission.permission_key == key))


@router.patch("/authz/matrix")
async def patch_matrix(body: MatrixPatch, db: SessionDep, user: CurrentUserPayload) -> dict:
    actor = _require_admin(user)
    roles, perms, granted, locks = await _load(db)
    role_codes = {r.code for r in roles}
    perm_keys = {p.key for p in perms}
    hit_locks = []
    for role, kv in body.changes.items():
        if role not in role_codes:
            raise HTTPException(status_code=422, detail=f"Unknown role '{role}'")
        for key, val in kv.items():
            if key not in perm_keys:
                raise HTTPException(status_code=422, detail=f"Unknown permission '{key}'")
            if (role, key) in locks and val is False:
                hit_locks.append({"role": role, "key": key})
    if hit_locks:
        raise HTTPException(status_code=409, detail={"locked": hit_locks})
    for role, kv in body.changes.items():
        for key, val in kv.items():
            await _apply_grant(db, role, key, val, actor)
            # mdm.vendor.write is driven SOLELY by vendor_master here (its own
            # matrix row is hidden in the UI), so mirroring val symmetrically is
            # safe: a revoke also clears any independent grant, and a delta never
            # carries both keys with conflicting values. This single-switch model
            # is what makes the revoke blast-radius and dict-ordering edges benign.
            coupled = COUPLED_PERMISSIONS.get(key)
            # Guard on perm_keys: only mirror when the coupled key is a
            # registered permission_def, else the FK insert would blow up an
            # env where phase-2 keys were never seeded.
            if coupled and coupled in perm_keys:
                await _apply_grant(db, role, coupled, val, actor)
    return _matrix(*await _load(db))


@router.get("/authz/defs")
async def get_defs(db: SessionDep, _: CurrentUserPayload) -> dict:
    roles, perms, _granted, locks = await _load(db)
    locked_for: dict[str, list[str]] = {}
    for role, key in locks:
        locked_for.setdefault(key, []).append(role)
    return {
        "roles": [{"code": r.code, "label": r.label, "sort": r.sort,
                   "is_active": r.is_active,
                   "assignable_as_primary": r.assignable_as_primary} for r in roles],
        "permissions": [{"key": p.key, "module": p.module, "label": p.label,
                         "sort": p.sort, "locked_for": sorted(locked_for.get(p.key, []))}
                        for p in perms],
    }


@router.get("/me/permissions")
async def my_permissions(db: SessionDep, user: CurrentUserPayload) -> dict:
    uid = uuid.UUID(user["sub"])
    u = (await db.execute(select(User).where(User.id == uid))).scalar_one_or_none()
    if u is None:
        raise HTTPException(status_code=404, detail="User not found")
    active = {r.code for r in (await db.execute(
        select(RoleDef).where(RoleDef.is_active.is_(True)))).scalars().all()}
    additional = [ur.role_code for ur in (await db.execute(
        select(UserRole).where(UserRole.user_id == uid))).scalars().all()
        if ur.role_code in active]
    my_roles = ([u.role] if u.role in active else []) + sorted(additional)
    roles, perms, granted, locks = await _load(db)
    result = {p.key: any((rc, p.key) in granted or (rc, p.key) in locks
                         for rc in my_roles) for p in perms}
    return {"permissions": result, "roles": ([u.role] + sorted(additional))}


@router.get("/authz/user-roles")
async def get_user_roles(db: SessionDep, user: CurrentUserPayload) -> dict:
    """Return every user's ADDITIONAL roles (system_admin only).

    Primary role lives on users.role (already returned by the epms /users
    list); this only covers the user_roles side table. Used to prefill the
    Access Control "User Roles" tab so saving a row never silently wipes
    additional roles the admin didn't intend to touch.
    """
    _require_admin(user)
    rows = (await db.execute(select(UserRole))).scalars().all()
    out: dict[str, list[str]] = {}
    for ur in rows:
        out.setdefault(str(ur.user_id), []).append(ur.role_code)
    for uid in out:
        out[uid] = sorted(out[uid])
    return {"user_roles": out}


class UserRolesPut(BaseModel):
    primary: str
    additional: list[str] = []


_POST_ROLES = frozenset({"gm", "opm", "vendor_manager", "finance_manager", "procurement_manager",
                         "finance_director"})


async def _post_conflict(db, user_id: uuid.UUID, wanted: set[str]) -> dict | None:
    """A post role may be held by exactly one ACTIVE user — as primary OR
    additional (PORTAL.md ROLE-002). A deactivated holder is not a conflict:
    _release_posts_from_inactive takes the post from them (ISS-0293)."""
    posts = wanted & _POST_ROLES
    if not posts:
        return None
    holder = (await db.execute(select(User.id, User.role, User.full_name, User.email).where(
        User.role.in_(posts), User.id != user_id, User.is_active.is_(True)))).first()
    if holder is not None:
        return {"role": holder[1], "held_by": str(holder[0]),
                "held_by_name": holder[2] or holder[3] or str(holder[0])}
    # outer join: a user_roles row counts even without its users row, as before
    row = (await db.execute(
        select(UserRole.role_code, UserRole.user_id, User.full_name, User.email)
        .outerjoin(User, User.id == UserRole.user_id)
        .where(UserRole.role_code.in_(posts), UserRole.user_id != user_id,
               or_(User.id.is_(None), User.is_active.is_(True))))).first()
    if row is not None:
        return {"role": row[0], "held_by": str(row[1]),
                "held_by_name": row[2] or row[3] or str(row[1])}
    return None


async def _release_posts_from_inactive(db, user_id: uuid.UUID, wanted: set[str],
                                       actor: uuid.UUID, assigned_to: str) -> list[uuid.UUID]:
    """ROLE-002 / ISS-0293: the posts in `wanted` that a DEACTIVATED user still
    holds are taken from them now, because an admin is assigning them to
    `user_id` (`assigned_to` is that user's email). An additional role is
    removed; a primary role becomes Requester. Same transaction as the
    assignment; call only after _post_conflict found no active holder. The
    user_roles row is deleted here, before the new holder's row is inserted,
    so uq_user_roles_singleton_post is never hit. One audit_log row each.
    Returns the released users' ids."""
    posts = wanted & _POST_ROLES
    if not posts:
        return []
    actor_email = (await db.execute(
        select(User.email).where(User.id == actor))).scalar_one_or_none()
    released: list[uuid.UUID] = []

    def _audit(holder_id: uuid.UUID, post: str, held_as: str) -> None:
        db.add(AuditLog(
            service="identity", action="post_released", actor_id=actor,
            actor_email=actor_email, object_type="user", object_id=holder_id,
            detail={"post": post, "held_as": held_as, "assigned_to": assigned_to,
                    "assigned_to_id": str(user_id),
                    "after": "requester" if held_as == "primary" else None,
                    "reason": "post held only by a deactivated user (ROLE-002)"}))

    for holder in (await db.execute(select(User).where(
            User.role.in_(posts), User.id != user_id, User.is_active.is_(False)))).scalars().all():
        post = holder.role
        holder.role = "requester"
        _audit(holder.id, post, "primary")
        released.append(holder.id)
    rows = (await db.execute(
        select(UserRole.user_id, UserRole.role_code)
        .join(User, User.id == UserRole.user_id)
        .where(UserRole.role_code.in_(posts), UserRole.user_id != user_id,
               User.is_active.is_(False)))).all()
    for holder_id, post in rows:
        await db.execute(delete(UserRole).where(
            UserRole.user_id == holder_id, UserRole.role_code == post))
        _audit(holder_id, post, "additional")
        released.append(holder_id)
    if released:
        await db.flush()
    return released


def _post_conflict_detail(conflict: dict, defs: dict) -> dict:
    """The 409 body for a post conflict. `conflict` keeps its machine-readable
    fields; `message` is what the Portal shows (ROLE-002: name the holder, and
    the post by its §4.2 label rather than its code)."""
    rd = defs.get(conflict["role"])
    label = rd.label if rd is not None else conflict["role"]
    holder = conflict["held_by_name"]
    return {"conflict": {**conflict, "role_label": label},
            "message": (f"{label} is already held by {holder}. Only one active user can "
                        f"hold this post; remove it from {holder} first.")}


async def _resync_inflight_approvals(db, authorization: str | None) -> str:
    """Commit the role change, then have the approval engine re-point in-flight
    approvals at whoever the new roles resolve to.

    The commit must happen first: approval-api reads the SHARED database over its
    own connection, so a re-sync fired inside this request's open transaction
    would re-resolve against the pre-change role and move nothing. Everything
    after it is best-effort — the role change is the primary operation and must
    survive an approval-api outage.
    """
    await db.commit()
    try:
        if not authorization or not authorization.lower().startswith("bearer "):
            raise RuntimeError("no bearer token on the request")
        result = await approval_client.resync_inflight(
            bearer_token=authorization.split(None, 1)[1])
        # `resynced` is the engine's per-document detail LIST, not a count.
        return f"ok: {len(result.get('resynced') or [])} document(s) re-synced"
    except Exception as e:
        _log.warning("role change committed but in-flight approval resync failed: %s", e)
        return f"failed: {e}"


@router.put("/authz/users/{user_id}/roles")
async def put_user_roles(user_id: uuid.UUID, body: UserRolesPut,
                         db: SessionDep, user: CurrentUserPayload,
                         authorization: str | None = Header(default=None)) -> dict:
    _require_admin(user)
    u = (await db.execute(select(User).where(User.id == user_id))).scalar_one_or_none()
    if u is None:
        raise HTTPException(status_code=404, detail="User not found")
    defs = {r.code: r for r in (await db.execute(select(RoleDef))).scalars().all()}
    codes = set(defs)
    if body.primary not in codes:
        raise HTTPException(status_code=422, detail=f"Unknown role '{body.primary}'")
    # ADDITIONAL-ONLY roles (erp_pa_officer / payment_officer) are granted through
    # user_roles and must never become users.role — payment_officer as a primary
    # role wins finance-api's PRIMARY-role payment short-circuit while bypassing
    # the whole additional-role model. The frontends filter their dropdowns on the
    # same flag from /authz/defs; this is the check that a direct API call hits.
    if not defs[body.primary].assignable_as_primary:
        raise HTTPException(
            status_code=422,
            detail=f"Role '{body.primary}' is an additional-only role and cannot be "
                   f"a primary role — grant it under Additional Roles instead")
    bad = [c for c in body.additional if c not in codes]
    if bad:
        raise HTTPException(status_code=422, detail=f"Unknown roles {bad}")
    conflict = await _post_conflict(db, user_id, {body.primary, *body.additional})
    if conflict is not None:
        raise HTTPException(status_code=409, detail=_post_conflict_detail(conflict, defs))
    await _release_posts_from_inactive(db, user_id, {body.primary, *body.additional},
                                       uuid.UUID(user["sub"]), u.email)
    primary_changed = u.role != body.primary
    u.role = body.primary
    await db.execute(delete(UserRole).where(UserRole.user_id == user_id))
    for code in set(body.additional) - {body.primary}:
        db.add(UserRole(user_id=user_id, role_code=code))

    # A PRIMARY role change re-routes approvals: department-scoped approve
    # tasks are pinned to a specific person at creation time, so the ones
    # already in flight still point at the previous holder until the engine
    # re-resolves them. Additional roles never drive that pinning, so they
    # deliberately do not trigger a re-sync.
    if not primary_changed:
        return {"routing_resync": None}
    return {"routing_resync": await _resync_inflight_approvals(db, authorization)}
