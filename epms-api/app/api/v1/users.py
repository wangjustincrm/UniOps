"""User management endpoints (system_admin only)."""
import csv
import io
import logging
import uuid
from datetime import datetime, timezone
from typing import Annotated, Literal

import sqlalchemy as sa
from fastapi import APIRouter, Depends, Header, HTTPException, Query, UploadFile, File, status
from fastapi.responses import Response
from pydantic import ValidationError
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import INITIAL_PASSWORD
from app.core.deps import CurrentUserPayload, SessionDep, require_roles
from app.core.security import hash_password
from app.crud.config import ADDITIONAL_ONLY_ROLES
from app.crud import department as dept_crud
from app.crud import user as user_crud
from app.models.admin_audit_log import AdminAuditLog
from app.models.department import Department
from app.models.user import User
from app.schemas.user import (
    VALID_ROLES,
    VALID_NOTIFICATION_CHANNELS,
    UserAdminResponse,
    UserBriefListResponse,
    UserBriefResponse,
    UserCreate,
    UserListResponse,
    UserUpdate,
    ErpImportRequest,
    ErpImportResponse,
    ErpImportCreated,
    ErpImportError,
    BulkCreateError,
    BulkCreateRequest,
    BulkCreateResponse,
)
from app.services import approval_client
from app.services.mdm_client import MdmClient

_log = logging.getLogger(__name__)

router = APIRouter(prefix="/users", tags=["users"])

AdminDep = Annotated[dict, Depends(require_roles("system_admin"))]

_CSV_HEADERS = ["email", "full_name", "role", "department_code", "is_active", "teams_account"]
_CSV_IMPORT_HEADERS = _CSV_HEADERS + ["password"]  # password optional on import

# gm/opm/vendor_manager/finance_manager/procurement_manager/finance_director are company-unique
# singleton POSTS (identity enforces one holder each — migration
# 0003_post_role_singleton + the cross-table 409 in PUT /authz/users/{id}/roles).
# finance_bp is deliberately excluded: it's a job FUNCTION many people hold,
# so multiple holders are expected and fine.
_POST_ROLES = frozenset({"gm", "opm", "vendor_manager", "finance_manager", "procurement_manager",
                         "finance_director"})

# The posts' labels as PORTAL.md §4.2 names them. A refusal names the post by
# its label and the holder by name (ROLE-002) — never the role code or a user id.
_POST_LABELS = {
    "gm": "General Manager",
    "opm": "Operations Manager",
    "procurement_manager": "Procurement Manager",
    "finance_manager": "Finance Manager",
    "finance_director": "Finance Director",
    "vendor_manager": "Vendor Manager",
}


def _role_assignable(role: str, current_role: str | None = None) -> bool:
    """The one primary-role check Add User, Edit User, CSV import and From
    ERP import share. A role in VALID_ROLES (dept_admin included, ISS-0175) is
    accepted. A role the user already holds is not validated (ISS-0293), so a
    Director / Supervisor user can be re-saved or re-imported unchanged;
    giving such a role to anyone else stays refused (PORTAL.md section 4.2:
    "not normally assigned"). Additional-only roles (ROLE-003) are not in
    VALID_ROLES, so they stay refused as a primary role."""
    return role == current_role or role in VALID_ROLES


# PORTAL.md section 4.2 labels of the additional-only roles (ROLE-003).
_ADDITIONAL_ONLY_LABELS = {
    "hr": "HR",
    "payment_officer": "Payment Officer",
    "erp_pa_officer": "ERP PA Officer",
    "finance_director": "Finance Director",
}


def _additional_only_message(role: str) -> str | None:
    """PORTAL.md ROLE-003: an additional-only role given as a PRIMARY role is
    refused with a message pointing to Additional Roles. Same text on Add
    User, Edit User, CSV import and From ERP import. None for any other role
    (those keep their own "invalid role" message)."""
    if role not in ADDITIONAL_ONLY_ROLES:
        return None
    label = _ADDITIONAL_ONLY_LABELS.get(role) or role.replace("_", " ").title()
    return (f"{label} can only be an additional role — assign it in "
            f"Access Control → User Roles.")


# ISS-0301: what an import reports when a row / item cannot be saved. The
# response gets a short plain reason; the database detail goes only to the
# server log. Neither ever carries the values written (SQLAlchemy's error text
# lists every parameter, the new user's password hash included).
_IMPORT_FIELD_LABELS = {
    "email": "E-mail",
    "full_name": "Full name",
    "teams_account": "Teams account",
    "erp_person_code": "ERP code",
    "password": "Password",
    "role": "Role",
}
_SAVE_FAILED = "Could not be saved (database error), see the server log"
_PG_STRING_TOO_LONG = "22001"


def _field_label(field: str) -> str:
    return _IMPORT_FIELD_LABELS.get(field) or field.replace("_", " ").capitalize()


def _too_long_reason(values: dict[str, str | None]) -> str | None:
    """Name the first imported value that is longer than its users column."""
    for field, value in values.items():
        col = User.__table__.c.get(field)
        limit = getattr(getattr(col, "type", None), "length", None)
        if value is not None and limit and len(value) > limit:
            return f"{_field_label(field)} is longer than {limit} characters"
    return None


def _import_failure(exc: Exception, values: dict[str, str | None]) -> tuple[str, str]:
    """(reason for the response, detail for the server log) for a row / item
    that could not be saved. Neither contains a value that was written."""
    if isinstance(exc, ValidationError):
        reasons, details = [], []
        for err in exc.errors(include_url=False, include_input=False):
            field = str(err["loc"][0]) if err.get("loc") else ""
            ctx = err.get("ctx") or {}
            if err["type"] == "string_too_long":
                reasons.append(f"{_field_label(field)} is longer than "
                               f"{ctx.get('max_length')} characters")
            elif err["type"] == "string_too_short":
                reasons.append(f"{_field_label(field)} must be at least "
                               f"{ctx.get('min_length')} characters")
            else:
                reasons.append(f"{_field_label(field) if field else 'A value'} is not valid")
            details.append(f"{field or '?'}: {err['type']}")
        return "; ".join(reasons) or "A value is not valid", "ValidationError " + "; ".join(details)
    if isinstance(exc, sa.exc.DBAPIError):
        orig = exc.orig
        state = None
        for e in (orig, getattr(orig, "__cause__", None)):
            state = state or getattr(e, "sqlstate", None) or getattr(e, "pgcode", None)
        # str(orig) is the driver's own message (no bound parameters);
        # exc.statement is the SQL with placeholders only.
        detail = f"{type(orig).__name__} sqlstate={state}: {orig} | SQL: {exc.statement}"
        if state == _PG_STRING_TOO_LONG:
            return _too_long_reason(values) or _SAVE_FAILED, detail
        return _SAVE_FAILED, detail
    if isinstance(exc, sa.exc.SQLAlchemyError):
        # Their text can quote an earlier DBAPIError with its parameters.
        return _SAVE_FAILED, f"{type(exc).__name__} (code {getattr(exc, 'code', None)})"
    return _SAVE_FAILED, f"{type(exc).__name__}: {exc}"


def _post_label(role: str) -> str:
    return _POST_LABELS.get(role, role)


def _post_held_message(role: str, holder: str) -> str:
    """ROLE-002 refusal: the post's label and its current holder's name."""
    return (f"{_post_label(role)} is already held by {holder}. Only one active user "
            f"can hold this post; remove it from {holder} first "
            f"(Admin → Access Control → User Roles).")


async def _post_conflict(db, role: str, exclude_user_id: uuid.UUID | None = None) -> str | None:
    """Return the NAME of another user already holding `role` as a
    singleton post — as PRIMARY role (users.role) OR ADDITIONAL role
    (identity's user_roles, same physical DB) — excluding exclude_user_id so
    re-saving the current holder is idempotent. Mirrors identity-api's
    authz.py::_post_conflict (same invariant, same physical DB): the
    partial unique index on user_roles (migration 0003_post_role_singleton)
    only guards ADDITIONAL-role assignment; a post set as a PRIMARY role via
    this admin endpoint is otherwise invisible to that invariant.

    The name is the holder's full name (falling back to the email, then the
    id, for a row that has none) — it goes straight into the refusal message.

    Returns None (no conflict) for non-post roles like finance_bp, which may
    have any number of holders.

    Only ACTIVE holders count (ROLE-002: "held by only one active user",
    ISS-0293). A post still held by a deactivated user is not a conflict:
    the caller releases it with _release_post_from_inactive before assigning.
    """
    if role not in _POST_ROLES:
        return None
    params: dict = {"role": role}
    # LEFT JOIN: an additional-role row still counts even if its users row
    # were missing (then the id is all there is to show), as before.
    name = "COALESCE(NULLIF(u.full_name, ''), NULLIF(u.email, ''), {id}::text)"
    primary_sql = (f"SELECT {name.format(id='u.id')} FROM users u "
                   "WHERE u.role = :role AND u.is_active")
    additional_sql = (f"SELECT {name.format(id='ur.user_id')} FROM user_roles ur "
                      "LEFT JOIN users u ON u.id = ur.user_id WHERE ur.role_code = :role "
                      "AND (u.id IS NULL OR u.is_active)")
    if exclude_user_id is not None:
        params["uid"] = str(exclude_user_id)
        primary_sql += " AND u.id != :uid"
        additional_sql += " AND ur.user_id != :uid"
    row = (await db.execute(sa.text(primary_sql), params)).first()
    if row is not None:
        return row[0]
    row = (await db.execute(sa.text(additional_sql), params)).first()
    return row[0] if row is not None else None


async def _release_post_from_inactive(db, role: str, *, assigned_to: str, actor: dict,
                                      exclude_user_id: uuid.UUID | None = None) -> list[uuid.UUID]:
    """ROLE-002 / ISS-0293: take a post from every DEACTIVATED user still
    holding it, because an admin is assigning it to `assigned_to` now.

    An additional-role holder loses that user_roles row; a primary-role holder
    becomes Requester. It runs in the assignment's own transaction (a later
    refusal rolls it back with the assignment), so call it only after
    _post_conflict found no ACTIVE holder and right before the assignment is
    written. Nothing is ever released on its own. Each release is one
    admin_audit_log row (entity 'user', action 'post_released'). Returns the
    released users' ids.
    """
    if role not in _POST_ROLES:
        return []
    actor_id = uuid.UUID(actor["sub"])
    actor_email = (await db.execute(
        select(User.email).where(User.id == actor_id))).scalar_one_or_none() or ""
    released: list[uuid.UUID] = []

    def _audit(holder_id, erp_code, held_as: str) -> None:
        db.add(AdminAuditLog(
            actor_id=actor_id, actor_email=actor_email, action="post_released",
            system="epms", entity="user", record_id=holder_id, record_number=erp_code,
            before={"role": role} if held_as == "primary" else {"additional_role": role},
            after={"role": "requester"} if held_as == "primary" else {"additional_role": None},
            cascade_summary={"post": role, "held_as": held_as, "assigned_to": assigned_to,
                             "reason": "post held only by a deactivated user (ROLE-002)"},
        ))

    q = select(User).where(User.role == role, User.is_active.is_(False))
    if exclude_user_id is not None:
        q = q.where(User.id != exclude_user_id)
    for holder in (await db.execute(q)).scalars().all():
        holder.role = "requester"
        _audit(holder.id, holder.erp_person_code, "primary")
        released.append(holder.id)

    params: dict = {"role": role}
    sql = ("SELECT ur.user_id, u.erp_person_code FROM user_roles ur "
           "JOIN users u ON u.id = ur.user_id "
           "WHERE ur.role_code = :role AND NOT u.is_active")
    if exclude_user_id is not None:
        params["uid"] = str(exclude_user_id)
        sql += " AND ur.user_id != :uid"
    for holder_id, erp_code in (await db.execute(sa.text(sql), params)).all():
        await db.execute(sa.text(
            "DELETE FROM user_roles WHERE user_id = :u AND role_code = :role"),
            {"u": str(holder_id), "role": role})
        _audit(holder_id, erp_code, "additional")
        released.append(holder_id)
    if released:
        await db.flush()
    return released


# ?sort= goes straight into ORDER BY, so only these keys are accepted (the
# SQL-injection boundary). Each sorts by what the Users table cell shows:
# - role: the cell shows a label ("Dept Manager", "ERP PA Officer") that is
#   the code with "_" → " " up to letter case, so lower(replace(code)) orders
#   exactly like the labels.
# - department: the department NAME, not the FK.
# - status: the cell shows "Active"/"Inactive" — Active sorts first ascending.
_USER_SORTABLE = {
    "full_name": func.lower(User.full_name),
    "email": func.lower(User.email),
    "role": func.lower(func.replace(User.role, "_", " ")),
    "department": (select(func.lower(Department.name))
                   .where(Department.id == User.department_id)
                   .correlate(User).scalar_subquery()),
    "erp_person_code": func.lower(User.erp_person_code),
    "status": sa.case((User.is_active.is_(True), 0), else_=1),
}


async def _with_dept_names(db: SessionDep, users: list[User]) -> list[UserAdminResponse]:
    """Attach department_name to each user in one extra query."""
    dept_ids = {u.department_id for u in users if u.department_id}
    dept_map: dict[uuid.UUID, str] = {}
    if dept_ids:
        result = await db.execute(
            select(Department.id, Department.name).where(Department.id.in_(dept_ids))
        )
        dept_map = {row.id: row.name for row in result}

    items = []
    for u in users:
        r = UserAdminResponse.model_validate(u)
        r.department_name = dept_map.get(u.department_id) if u.department_id else None
        items.append(r)
    return items


@router.get("", response_model=UserListResponse)
async def list_users(
    db: SessionDep,
    _: AdminDep,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=200),
    search: str | None = None,
    role: str | None = None,
    is_active: bool | None = None,
    sort: str | None = Query(None),
    dir: Literal["asc", "desc"] = Query("asc"),
):
    """List users with optional search, role filter, and pagination.

    sort/dir: one of _USER_SORTABLE (Portal → Admin → Users headers); no sort
    keeps the historical full_name order."""
    if sort is not None and sort not in _USER_SORTABLE:
        raise HTTPException(status_code=422, detail=f"unknown sort column {sort!r}")
    q = select(User)
    if sort is None:
        q = q.order_by(User.full_name)
    else:
        col = _USER_SORTABLE[sort]
        col = col.asc() if dir == "asc" else col.desc()
        q = q.order_by(col.nulls_last(), User.id.asc())
    if search:
        q = q.where(
            or_(User.full_name.ilike(f"%{search}%"), User.email.ilike(f"%{search}%"))
        )
    if role:
        q = q.where(User.role == role)
    if is_active is not None:
        q = q.where(User.is_active == is_active)

    total = (await db.execute(select(func.count()).select_from(q.subquery()))).scalar_one()
    q = q.offset((page - 1) * page_size).limit(page_size)
    users = list((await db.execute(q)).scalars().all())
    items = await _with_dept_names(db, users)
    return UserListResponse(items=items, total=total)


@router.get("/export")
async def export_users(db: SessionDep, _: AdminDep):
    """Export all users as CSV."""
    result = await db.execute(select(User).order_by(User.full_name))
    users = list(result.scalars().all())

    dept_result = await db.execute(select(Department.id, Department.code))
    dept_code_map: dict[uuid.UUID, str] = {row.id: row.code for row in dept_result}

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(_CSV_IMPORT_HEADERS)
    for u in users:
        writer.writerow([
            u.email,
            u.full_name,
            u.role,
            dept_code_map.get(u.department_id, "") if u.department_id else "",
            "true" if u.is_active else "false",
            u.teams_account or "",
            "",  # password blank on export
        ])

    return Response(
        content=buf.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="users.csv"'},
    )


# ── Public directory ─────────────────────────────────────────────────────────
# Open to ANY authenticated UniOps user. Returns only non-sensitive fields:
# id / full_name / email / department_id / department_name. Used by VMS Host
# search (PRD §6.2) and any other module that needs a "who is this person"
# lookup without the admin-only payload.
#
# IMPORTANT: these routes MUST be defined before `/{user_id}` to avoid being
# shadowed by the path-parameter route below.

@router.get("/directory", response_model=UserBriefListResponse)
async def list_users_directory(
    db: SessionDep,
    _: CurrentUserPayload,
    search: str | None = None,
    role: str | None = None,
    department_id: uuid.UUID | None = None,
    department_ids: Annotated[list[uuid.UUID] | None, Query()] = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
):
    """List active users with optional name/email search, role and department
    filters. Non-admin (any authenticated user) — powers pickers like the PR
    list's Requester filter.

    `department_ids` (repeatable) scopes to MULTIPLE departments and takes
    precedence over the single `department_id`; it is what lets the PR list's
    Requester picker cover a Director's / GM's several scoped departments
    instead of a single one. Passing an empty `department_ids` list is treated
    as "no department filter" (fall through to `department_id` if given).

    Limited to `is_active=True` (inactive users should not appear in pickers).
    """
    q = select(User).where(User.is_active.is_(True)).order_by(User.full_name)
    if search:
        q = q.where(
            or_(User.full_name.ilike(f"%{search}%"), User.email.ilike(f"%{search}%"))
        )
    if role:
        q = q.where(User.role == role)
    if department_ids:
        q = q.where(User.department_id.in_(department_ids))
    elif department_id is not None:
        q = q.where(User.department_id == department_id)

    total = (await db.execute(select(func.count()).select_from(q.subquery()))).scalar_one()
    q = q.offset((page - 1) * page_size).limit(page_size)
    users = list((await db.execute(q)).scalars().all())

    # Resolve department names in one extra query.
    dept_ids = {u.department_id for u in users if u.department_id}
    dept_name_map: dict[uuid.UUID, str] = {}
    if dept_ids:
        dept_result = await db.execute(
            select(Department.id, Department.name).where(Department.id.in_(dept_ids))
        )
        dept_name_map = {row.id: row.name for row in dept_result}

    items = []
    for u in users:
        r = UserBriefResponse.model_validate(u)
        r.department_name = dept_name_map.get(u.department_id) if u.department_id else None
        items.append(r)

    return UserBriefListResponse(items=items, total=total)


@router.get("/directory/{user_id}", response_model=UserBriefResponse)
async def get_user_directory(
    user_id: uuid.UUID,
    db: SessionDep,
    _: CurrentUserPayload,
):
    """Single brief lookup by user id. Returns 404 if user does not exist
    or is inactive (we hide inactive users to match the list endpoint)."""
    user = await user_crud.get_by_id(db, user_id)
    if user is None or not user.is_active:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")

    r = UserBriefResponse.model_validate(user)
    if user.department_id:
        dept_result = await db.execute(
            select(Department.name).where(Department.id == user.department_id)
        )
        r.department_name = dept_result.scalar_one_or_none()
    return r


@router.post("/import")
async def import_users(
    db: SessionDep,
    admin: AdminDep,
    file: UploadFile = File(...),
):
    """Import users from CSV. Creates new users, updates existing by email."""
    content = await file.read()
    try:
        text = content.decode("utf-8-sig")  # handle Excel BOM
    except UnicodeDecodeError:
        text = content.decode("latin-1")

    reader = csv.DictReader(io.StringIO(text))

    dept_result = await db.execute(select(Department.id, Department.code))
    dept_code_map: dict[str, uuid.UUID] = {row.code: row.id for row in dept_result}

    created, updated = 0, 0
    errors: list[str] = []
    # Track singleton posts claimed by an earlier row IN THIS SAME FILE, keyed
    # by role -> the email that claimed it. The per-row DB check below only
    # sees a prior row once it has been flushed; this in-loop set is a second,
    # explicit guard so two rows in one CSV can never both claim e.g. `gm`
    # regardless of flush timing.
    claimed_posts: dict[str, str] = {}

    for i, row in enumerate(reader, start=2):
        email = ""
        values: dict[str, str | None] = {}
        try:
            email = (row.get("email") or "").strip().lower()
            if not email:
                errors.append(f"Row {i}: email is required")
                continue

            full_name = (row.get("full_name") or "").strip()
            role = (row.get("role") or "requester").strip()
            dept_code = (row.get("department_code") or "").strip()
            is_active_raw = (row.get("is_active") or "true").strip().lower()
            is_active = is_active_raw in ("true", "1", "yes")
            teams_account = (row.get("teams_account") or "").strip() or None
            password = (row.get("password") or "").strip() or None
            values = {"email": email, "full_name": full_name, "teams_account": teams_account}

            existing = await user_crud.get_by_email(db, email)

            # Same check as Edit User (ISS-0296): a row from GET /export that
            # keeps a user's current role imports back (USR-004).
            if not _role_assignable(role, existing.role if existing else None):
                refusal = _additional_only_message(role) or f"invalid role '{role}'"
                errors.append(f"Row {i} ({email}): {refusal}")
                continue

            dept_id = dept_code_map.get(dept_code) if dept_code else None
            if dept_code and dept_id is None:
                errors.append(f"Row {i} ({email}): department code '{dept_code}' not found")
                continue

            if role in _POST_ROLES:
                claimed_by = claimed_posts.get(role)
                if claimed_by is not None and claimed_by != email:
                    errors.append(
                        f"Row {i} ({email}): {_post_label(role)} is already given to "
                        f"{claimed_by} earlier in this file. Only one active user "
                        f"can hold this post"
                    )
                    continue
                conflict = await _post_conflict(
                    db, role, exclude_user_id=existing.id if existing else None
                )
                if conflict is not None:
                    errors.append(
                        f"Row {i} ({email}): {_post_held_message(role, conflict)}"
                    )
                    continue

            if not existing and not full_name:
                errors.append(f"Row {i} ({email}): full_name required for new users")
                continue

            # Each row is saved in its own savepoint (ISS-0296): a row that
            # fails when written is rolled back on its own (with any post it
            # released) and listed under errors; the other rows are saved.
            # Before, one such row broke the session and the whole import
            # answered 500 with nothing saved.
            async with db.begin_nested():
                if existing:
                    if existing.role != role:
                        await _release_post_from_inactive(
                            db, role, assigned_to=email, actor=admin, exclude_user_id=existing.id)
                    if full_name:
                        existing.full_name = full_name
                    existing.role = role
                    existing.is_active = is_active
                    existing.department_id = dept_id
                    existing.teams_account = teams_account
                    if password:
                        existing.hashed_password = hash_password(password)
                        existing.must_change_password = True
                        existing.password_changed_at = datetime.now(timezone.utc)
                    await db.flush()
                else:
                    await _release_post_from_inactive(db, role, assigned_to=email, actor=admin)
                    auto_pwd = password or INITIAL_PASSWORD
                    body = UserCreate(
                        email=email,
                        full_name=full_name,
                        role=role,
                        department_id=dept_id,
                        is_active=is_active,
                        password=auto_pwd,
                        teams_account=teams_account,
                    )
                    await user_crud.create_admin(db, body)
        except Exception as exc:
            # ISS-0301: a plain reason in the response; the detail (never a
            # value, the password or its hash) only in the server log.
            reason, detail = _import_failure(exc, values)
            _log.warning("CSV user import: row %d (%s) not saved: %s", i, email or "-", detail)
            errors.append(f"Row {i} ({email}): {reason}" if email else f"Row {i}: {reason}")
            continue
        if role in _POST_ROLES:
            # Only a saved row claims the post for the rest of this file.
            claimed_posts[role] = email
        if existing:
            updated += 1
        else:
            created += 1

    return {"created": created, "updated": updated, "errors": errors}


@router.post("", response_model=UserAdminResponse, status_code=status.HTTP_201_CREATED)
async def create_user(body: UserCreate, db: SessionDep, admin: AdminDep):
    if not _role_assignable(body.role):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(_additional_only_message(body.role)
                    or f"Invalid role. Must be one of: {sorted(VALID_ROLES)}"),
        )
    conflict = await _post_conflict(db, body.role)
    if conflict is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=_post_held_message(body.role, conflict),
        )
    erp_code = (body.erp_person_code or "").strip()
    if not erp_code:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="ERP Code is required",
        )
    body.erp_person_code = erp_code
    if await user_crud.get_by_erp_person_code(db, erp_code):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"ERP Code already in use: {erp_code}")
    if await user_crud.get_by_email(db, body.email):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Email already registered")
    await _release_post_from_inactive(db, body.role, assigned_to=body.email, actor=admin)
    user = await user_crud.create_admin(db, body)
    items = await _with_dept_names(db, [user])
    return items[0]


@router.get("/{user_id}", response_model=UserAdminResponse)
async def get_user(user_id: uuid.UUID, db: SessionDep, _: AdminDep):
    user = await user_crud.get_by_id(db, user_id)
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    items = await _with_dept_names(db, [user])
    return items[0]


# Fields whose value decides WHICH person the approval engine pins a
# department-scoped approve task to (_get_dept_manager_id / _resolve_supervisor).
# Editing any of them strands the in-flight tasks that were pinned to the old
# answer, so the edit has to re-sync them.
_ROUTING_FIELDS = ("role", "department_id", "is_active", "supervisor_id")


def _routing_snapshot(user: User) -> tuple:
    return tuple(getattr(user, f) for f in _ROUTING_FIELDS)


async def _resync_inflight_approvals(db: AsyncSession, authorization: str | None) -> str:
    """Commit the user edit, then ask the approval engine to hand in-flight
    approvals to whoever the new state resolves to.

    The commit is not optional: approval-api reads the SHARED database over its
    own connection, so a resync fired before this request's transaction lands
    would re-resolve against the pre-edit user and change nothing. Best-effort
    after that — the edit is the primary operation and must survive an
    approval-api outage; the caller reports the outcome instead.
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
        _log.warning("user edit committed but in-flight approval resync failed: %s", e)
        return f"failed: {e}"


@router.patch("/{user_id}", response_model=UserAdminResponse)
async def update_user(user_id: uuid.UUID, body: UserUpdate, db: SessionDep, admin: AdminDep,
                      authorization: str | None = Header(default=None)):
    user = await user_crud.get_by_id(db, user_id)
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    routing_before = _routing_snapshot(user)

    # User Management always sends the current role back (ISS-0293): a role
    # that is not being changed is not validated, so a user whose primary role
    # is outside VALID_ROLES (e.g. director / supervisor) can still be edited.
    # Assigning such a role to someone who does not hold it stays refused.
    if body.role is not None and body.role != user.role:
        if not _role_assignable(body.role, user.role):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=(_additional_only_message(body.role)
                        or f"Invalid role. Must be one of: {sorted(VALID_ROLES)}"),
            )
        conflict = await _post_conflict(db, body.role, exclude_user_id=user.id)
        if conflict is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=_post_held_message(body.role, conflict),
            )
        await _release_post_from_inactive(db, body.role, assigned_to=user.email, actor=admin,
                                          exclude_user_id=user.id)
        user.role = body.role

    if body.department_id is not None:
        if await dept_crud.get_by_id(db, body.department_id) is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Department not found")
        user.department_id = body.department_id

    # supervisor_id: omitting leaves unchanged; sending null explicitly clears it.
    # Uses model_fields_set to distinguish "omitted" from "sent as null".
    if "supervisor_id" in body.model_fields_set:
        user.supervisor_id = body.supervisor_id

    # ERP Code is freely editable for any user; only uniqueness is enforced.
    if body.erp_person_code is not None:
        new_code = body.erp_person_code.strip()
        if new_code and new_code != user.erp_person_code:
            existing = await user_crud.get_by_erp_person_code(db, new_code)
            if existing and existing.id != user.id:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"ERP Code already in use: {new_code}",
                )
        user.erp_person_code = new_code or None

    if body.full_name is not None:
        user.full_name = body.full_name
    if body.email is not None:
        user.email = body.email.lower()
    if body.is_active is not None:
        user.is_active = body.is_active
    if body.password is not None:
        user.hashed_password = hash_password(body.password)
        user.must_change_password = True
        user.password_changed_at = datetime.now(timezone.utc)
    if body.teams_account is not None:
        user.teams_account = body.teams_account or None
    if body.notification_channel is not None:
        if body.notification_channel not in VALID_NOTIFICATION_CHANNELS:
            raise HTTPException(
                status_code=422,
                detail=f"Invalid notification_channel. Must be one of: {sorted(VALID_NOTIFICATION_CHANNELS)}",
            )
        user.notification_channel = body.notification_channel

    await db.flush()
    await db.refresh(user)
    items = await _with_dept_names(db, [user])
    item = items[0]

    if _routing_snapshot(user) != routing_before:
        item.routing_resync = await _resync_inflight_approvals(db, authorization)
    return item


@router.delete("/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_user(user_id: uuid.UUID, db: SessionDep, _: AdminDep,
                      authorization: str | None = Header(default=None)):
    user = await user_crud.get_by_id(db, user_id)
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    was_active = user.is_active
    user.is_active = False
    await db.flush()
    # A deactivated approver can no longer be resolved by the engine — their
    # pinned approve tasks have to be handed over (204: log-only, no body).
    if was_active:
        await _resync_inflight_approvals(db, authorization)


def _extract_bearer(authorization: str | None) -> str:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="missing bearer token")
    return authorization.split(None, 1)[1]


@router.post("/bulk-create", response_model=BulkCreateResponse)
async def bulk_create_users(body: BulkCreateRequest, db: SessionDep, _: AdminDep):
    """Staff → Create users (EMPLOYEES.md UGEN-004). All Requesters, on the same
    initial password as an ERP import. A row that fails is reported; the others stay."""
    created: list[ErpImportCreated] = []
    errors: list[BulkCreateError] = []
    for item in body.items:
        code = item.erp_person_code.strip()
        email = (item.email or "").strip().lower()
        if not email:
            errors.append(BulkCreateError(erp_person_code=code, reason="no email"))
        elif await user_crud.get_by_email(db, email):
            errors.append(BulkCreateError(erp_person_code=code, reason=f"email already in use: {email}"))
        elif await user_crud.get_by_erp_person_code(db, code):
            errors.append(BulkCreateError(erp_person_code=code, reason="already has a user"))
        else:
            db.add(User(
                email=email, hashed_password=hash_password(INITIAL_PASSWORD), full_name=item.full_name,
                role="requester", department_id=item.department_id, is_active=True,
                must_change_password=True, erp_person_code=code,
                password_changed_at=datetime.now(timezone.utc),
            ))
            await db.flush()
            created.append(ErpImportCreated(email=email, full_name=item.full_name, temp_password=INITIAL_PASSWORD))
    await db.commit()
    return BulkCreateResponse(created=created, errors=errors)


@router.post("/import-from-erp", response_model=ErpImportResponse)
async def import_users_from_erp(
    body: ErpImportRequest,
    db: SessionDep,
    admin: AdminDep,
    authorization: str | None = Header(default=None),
):
    bearer = _extract_bearer(authorization)
    created: list[ErpImportCreated] = []
    errors: list[ErpImportError] = []
    # Same in-loop guard as the CSV importer: this endpoint only ever creates
    # new users (an existing email is always an error below), so there is no
    # "current holder" to exclude — but two items in the SAME request can
    # still both claim a singleton post before either is committed.
    claimed_posts: dict[str, str] = {}
    claimed_names: dict[str, str] = {}  # role -> that person's name, for the message

    async with MdmClient(bearer_token=bearer) as mdm:
        for item in body.items:
            try:
                person = await mdm.get_person(item.erp_person_code)
            except Exception as e:
                # ISS-0301: no raw exception text in the response.
                _log.warning("From ERP import: %s not read from mdm-api: %s: %s",
                             item.erp_person_code, type(e).__name__, e)
                errors.append(ErpImportError(
                    erp_person_code=item.erp_person_code,
                    reason="Could not read this person from the ERP mirror, see the server log"))
                continue
            if not person:
                errors.append(ErpImportError(erp_person_code=item.erp_person_code, reason="ERP person not found in mdm-api mirror"))
                continue

            role = item.role or "requester"
            if not _role_assignable(role):
                errors.append(ErpImportError(erp_person_code=item.erp_person_code,
                                             reason=_additional_only_message(role) or f"invalid role: {role}"))
                continue

            dept_id = item.department_id
            if dept_id is None and person.get("department_code"):
                dept = await dept_crud.get_by_code(db, person["department_code"])
                if dept:
                    dept_id = dept.id

            if await user_crud.get_by_email(db, item.email):
                errors.append(ErpImportError(erp_person_code=item.erp_person_code, reason=f"email already exists: {item.email}"))
                continue
            existing_erp = await user_crud.get_by_erp_person_code(db, item.erp_person_code)
            if existing_erp:
                errors.append(ErpImportError(erp_person_code=item.erp_person_code, reason="already imported"))
                continue

            if role in _POST_ROLES:
                claimed_by = claimed_posts.get(role)
                if claimed_by is not None and claimed_by != item.erp_person_code:
                    errors.append(ErpImportError(
                        erp_person_code=item.erp_person_code,
                        reason=f"{_post_label(role)} is already given to "
                               f"{claimed_names.get(role) or claimed_by} (ERP {claimed_by}) "
                               f"earlier in this import. Only one active user can hold this post",
                    ))
                    continue
                conflict = await _post_conflict(db, role)
                if conflict is not None:
                    errors.append(ErpImportError(
                        erp_person_code=item.erp_person_code,
                        reason=_post_held_message(role, conflict),
                    ))
                    continue

            temp_pw = INITIAL_PASSWORD
            user = User(
                email=item.email.strip().lower(),
                hashed_password=hash_password(temp_pw),
                full_name=person.get("person_name") or item.email,
                role=role,
                department_id=dept_id,
                is_active=item.is_active,
                must_change_password=True,
                erp_person_code=item.erp_person_code,
                erp_imported=True,
                password_changed_at=datetime.now(timezone.utc),
            )
            values = {"email": user.email, "full_name": user.full_name,
                      "erp_person_code": user.erp_person_code}
            # Each item is saved in its own savepoint (ISS-0296): an item that
            # fails when written is rolled back on its own (with any post it
            # released) and reported; the items saved before it stay saved,
            # so every item listed in `created` really exists. Rolling back
            # the whole transaction here used to undo the earlier items while
            # the response still listed them as created.
            try:
                async with db.begin_nested():
                    if role in _POST_ROLES:
                        await _release_post_from_inactive(db, role, assigned_to=item.email,
                                                          actor=admin)
                    db.add(user)
                    await db.flush()
            except Exception as e:
                # ISS-0301: a plain reason in the response; the detail (never a
                # value, the password or its hash) only in the server log.
                reason, detail = _import_failure(e, values)
                _log.warning("From ERP import: %s not saved: %s", item.erp_person_code, detail)
                errors.append(ErpImportError(erp_person_code=item.erp_person_code, reason=reason))
                continue
            if role in _POST_ROLES:
                # Only a saved item claims the post for the rest of this import.
                claimed_names[role] = person.get("person_name") or item.email
                claimed_posts[role] = item.erp_person_code
            created.append(ErpImportCreated(
                email=user.email, full_name=user.full_name, temp_password=temp_pw,
            ))

        await db.commit()

    return ErpImportResponse(created=created, errors=errors)
