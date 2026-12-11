"""Active approval delegations — READ-ONLY sibling copy.

⚠️ SIBLING COPY of approval-api/app/crud/delegation.py (authoritative) and
expense-api/app/core/delegation.py. epms never writes this table.

WHY `today` IS A BIND PARAMETER, NOT `CURRENT_DATE`:
the containers set no TZ, so a database-side date is the UTC date. Between
20:00 and midnight in Toronto that is already tomorrow, which would expire a
window four hours early on its last day. Passing the plant-local date in also
lets tests assert the boundaries without touching a clock.
"""
import uuid
from datetime import date

import sqlalchemy as sa
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.plant_time import plant_today

_ACTIVE = """
      revoked_at IS NULL
  AND start_date <= :today
  AND end_date   >= :today
  AND EXISTS (SELECT 1 FROM users u
              WHERE u.id = d.delegate_user_id AND u.is_active)
"""

# Mirrors _PERSONAL_APPROVAL_ROLES in app/crud/task.py. Defined literally rather
# than imported to avoid a cycle: app.crud.task imports from this module.
_PERSONAL_APPROVAL_ROLES = frozenset({"director", "supervisor"})


def local_today() -> date:
    """Today's calendar date at the plant, not in UTC — the zone is the
    Company Settings one (app.core.plant_time). Kept under this name because
    the approval-api / expense-api sibling copies and many callers use it."""
    return plant_today()


async def active_delegator_ids(
    db: AsyncSession, delegate_user_id: uuid.UUID, today: date | None = None,
) -> set[uuid.UUID]:
    """People whose approvals `delegate_user_id` may act on today.

    One level only — delegation is not transitive. A delegate may legitimately
    cover several delegators at once (the exclusion constraint is per
    delegator, not per delegate), so this returns a set.
    """
    rows = (await db.execute(text(
        f"SELECT d.delegator_user_id FROM approval_delegations d "
        f"WHERE d.delegate_user_id = :me AND {_ACTIVE}"),
        {"me": str(delegate_user_id), "today": today or local_today()},
    )).scalars().all()
    return set(rows)


async def active_delegate_id(
    db: AsyncSession, delegator_user_id: uuid.UUID, today: date | None = None,
) -> uuid.UUID | None:
    """Who is standing in for `delegator_user_id` today, if anyone.

    At most one row can match: the exclusion constraint forbids overlapping
    live windows for one delegator.
    """
    return (await db.execute(text(
        f"SELECT d.delegate_user_id FROM approval_delegations d "
        f"WHERE d.delegator_user_id = :who AND {_ACTIVE}"),
        {"who": str(delegator_user_id), "today": today or local_today()},
    )).scalar_one_or_none()


async def active_delegate_ids(
    db: AsyncSession, delegator_ids: set[uuid.UUID], today: date | None = None,
) -> dict[uuid.UUID, uuid.UUID]:
    """Batched form of `active_delegate_id`: who is standing in for each of
    `delegator_ids` today, if anyone. One query for the whole set instead of
    one query per delegator — `enrich_current_step` (app/crud/current_step.py)
    used to call `active_delegate_id` in a loop, once per unique approver on
    the page, which is an N+1 on every PR/PO/PA list render.

    ⚠️ EPMS-ONLY, not a sibling-copy addition: approval-api's and expense-api's
    delegation modules have no caller that fans this lookup out over a list of
    ids, so there is no matching N+1 to batch there today. If either ever
    grows one, add the equivalent helper there too.

    Returns only the delegators who currently have an active stand-in
    (missing key = no delegate today), same semantics as `active_delegate_id`
    returning None.
    """
    if not delegator_ids:
        return {}
    ids = [str(i) for i in delegator_ids]
    rows = (await db.execute(text(
        f"SELECT d.delegator_user_id, d.delegate_user_id FROM approval_delegations d "
        f"WHERE d.delegator_user_id = ANY(:ids) AND {_ACTIVE}"),
        {"ids": ids, "today": today or local_today()},
    )).all()
    return {row[0]: row[1] for row in rows}


async def delegated_broadcast_roles(
    db: AsyncSession, delegator_ids: set[uuid.UUID],
) -> set[str]:
    """Role codes the given delegators hold, for matching ROLE-POOL tasks
    (assigned_user_id IS NULL).

    ⚠️ Never feed this into _effective_role_codes. That function decides
    document VISIBILITY SCOPE in access_scope.build_scope — unioning a
    delegator's roles into it would hand the delegate the delegator's entire
    company-wide scope, far beyond approving their tasks.
    """
    if not delegator_ids:
        return set()
    ids = [str(i) for i in delegator_ids]
    # is_active is filtered on BOTH halves of the union (mirrors
    # access_scope.role_holder_ids): a deactivated delegator is not a role
    # holder anywhere else in the system, so neither their PRIMARY role
    # (users.role) nor their ADDITIONAL roles (user_roles) should leak into
    # a delegate's broadcast-role set — surfacing role-pool tasks to the
    # delegate on behalf of someone no longer treated as holding the role.
    rows = (await db.execute(sa.text(
        # A primary-only Finance BP approves nothing as Finance BP, so neither
        # does their stand-in (PORTAL.md 4.2, ISS-0391).
        "SELECT role FROM users WHERE id = ANY(:ids) AND is_active AND role <> 'finance_bp' "
        "UNION "
        "SELECT ur.role_code FROM user_roles ur "
        " JOIN users u ON u.id = ur.user_id "
        " WHERE ur.user_id = ANY(:ids) AND u.is_active"),
        {"ids": ids})).scalars().all()
    return {r for r in rows if r} - _PERSONAL_APPROVAL_ROLES
