"""Enrich list items with their current approval step, sourced from the open
approve_{doctype} task (the resync-authoritative 'real current step') rather
than approval_step_idx, which over-budget injection and stale routing can skew.
"""
import asyncio
import time

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.delegation import active_delegate_ids
from app.models.task import Task
from app.models.user import User

# English labels matching the default workflow node labels.
ROLE_LABELS: dict[str, str] = {
    "supervisor": "Supervisor",
    "ap_clerk": "AP Clerk",
    "dept_manager": "Dept Manager",
    "director": "Director",
    "procurement_manager": "Procurement Manager",
    "gm_or_opm": "GM / OPM",
    "finance_bp": "Finance BP",
    "finance_manager": "Finance Manager",
    "finance_director": "Finance Director",
    "vendor_manager": "Vendor Manager",
    "payment_officer": "Payment Officer",
}

# Chain order for grouping/sorting — independent of per-doc approval_step_idx so
# over-budget step injection cannot distort the grouping.
ROLE_ORDER: dict[str, int] = {
    "supervisor": 10,
    "dept_manager": 20,
    "director": 30,
    "procurement_manager": 35,
    # A gm_or_opm step is assigned as the resolved post (gm or opm), so open
    # tasks carry those codes; the Freight PA chain runs OPM before GM.
    "opm": 39,
    "gm_or_opm": 40,
    "gm": 40,
    "ap_clerk": 45,        # legacy PA review step, before Finance BP
    "finance_bp": 50,
    "finance_manager": 60,
    "finance_director": 65,
    "vendor_manager": 70,
}


# Statuses in which a document is waiting on an approver. `submitted` is the
# first step: the engine sets it on submit and only moves to in_review after
# the first approval, so reading in_review alone showed nothing for a PR still
# waiting on its first approver — the lists left Current Step blank and the
# Assistant read the empty step as "approval complete" (ISS-0047, ISS-0076).
AWAITING_APPROVAL = ("submitted", "in_review")


# A document whose current step is unknown (no open task, or a role not in
# ROLE_ORDER) gets a NULL step, so the caller's nulls_last keeps it after every
# known step in BOTH directions — "no value sorts last" (PRD UI-SORT-003).


def status_step_sort_keys(status_col, id_col, doc_type: str) -> tuple:
    """ORDER BY keys for a list's Status column, in SQL so a paged list sorts
    across all pages: status, then (awaiting approval only) the current step's
    place in the approval chain, then that step's approver name (named before
    the role pool once the caller adds nulls_last).

    The current step is the one enrich_current_step shows: the EARLIEST open
    approve_{doc_type} task of the document — same filter, same order. Outside
    submitted / in_review both step keys are NULL, as the step hint is never
    shown there.
    """
    def _earliest_open_task(col):
        return (
            select(col)
            .select_from(Task)
            .outerjoin(User, User.id == Task.assigned_user_id)
            .where(
                Task.document_type == doc_type,
                Task.type == f"approve_{doc_type}",
                Task.is_completed == False,  # noqa: E712
                Task.document_id == id_col,
            )
            .order_by(Task.created_at.asc(), Task.id.asc())
            .limit(1)
            .correlate_except(Task, User)
            .scalar_subquery()
        )

    awaiting = status_col.in_(AWAITING_APPROVAL)
    step_order = case(
        (awaiting, case(ROLE_ORDER, value=_earliest_open_task(Task.assigned_role),
                         else_=None)),
        else_=None,
    )
    approver = case((awaiting, _earliest_open_task(func.lower(User.full_name))), else_=None)
    return (status_col, step_order, approver)


def role_label(role: str) -> str:
    return ROLE_LABELS.get(role) or role.replace("_", " ").title()


# ── Configured step names (ISS-0107/0144, rule question 6) ────────────────────
# The approval flow is whatever the approval engine is configured with, so the
# step a document waits on is shown by its configured name ("AP Review",
# "Finance Director of Oversea Department") rather than a fixed role name.
# One engine call per in-review document on the page, at most 10 at a time,
# remembered for a minute; no token or no engine → the fixed name, as before.
_STEP_ROLE_ALIASES = {"gm_or_opm": {"gm", "opm"}}
_STEPS_TTL = 60.0
_steps_cache: dict[tuple[str, str], tuple[float, list[dict]]] = {}


def _step_matches(step_role: str | None, task_role: str | None) -> bool:
    if not step_role or not task_role:
        return False
    return task_role == step_role or task_role in _STEP_ROLE_ALIASES.get(step_role, set())


async def _configured_steps(doc_type: str, doc_id, token: str, sem: asyncio.Semaphore) -> list[dict]:
    key = (doc_type, str(doc_id))
    hit = _steps_cache.get(key)
    if hit and time.monotonic() - hit[0] < _STEPS_TTL:
        return hit[1]
    from app.services import approval_client
    async with sem:
        try:
            steps = await approval_client.get_workflow_steps(doc_type, str(doc_id), token)
        except Exception:  # noqa: BLE001 — a label never fails a list
            steps = []
    _steps_cache[key] = (time.monotonic(), steps)
    return steps


def configured_label(steps: list[dict], step_idx: int | None, task_role: str) -> str | None:
    """The configured name of the step the open task belongs to: the step at
    the document's step index when its role is the task's, else the first step
    with that role; None when no step has it (workflow edited since)."""
    if step_idx is not None and 0 <= step_idx < len(steps):
        s = steps[step_idx]
        if s.get("label") and _step_matches(s.get("role"), task_role):
            return s["label"]
    for s in steps:
        if s.get("label") and _step_matches(s.get("role"), task_role):
            return s["label"]
    return None


# Steps routed to a role pool (PRD §3.3 role tokens: the company posts, Finance
# BP, AP Clerk) open ONE task with no assigned user, so the task alone names no
# one — every PO step, and most PA / agreement / over-budget PR steps, read as a
# bare post on the timeline (ISS-0085/0088). For these the step names the
# post's current holders, the people the engine routes the pool task to.
POOL_ROLES = frozenset({
    "gm", "opm", "procurement_manager", "finance_manager", "finance_director",
    "vendor_manager", "finance_bp", "ap_clerk",
})
_POOL_NAMES_SHOWN = 3


def _approver_label(name: str | None, stand_in: str | None) -> str | None:
    """"Sivers" normally; "Sivers (delegated: Mohammadi)" while she is away, so
    a reader can tell why someone else is expected to act."""
    if name and stand_in:
        return f"{name} (delegated: {stand_in})"
    return name


async def task_waiting_on(db: AsyncSession, task: Task | None) -> str | None:
    """Who one open task waits on, worded as an open approval step names it
    (enrich_current_step): the assignee, or the holders of a pool role
    ("Ji, Monga, Sun +5"), each with a stand-in while delegated. For steps that
    are not approval tasks, e.g. a settlement's Finance BP Confirmation
    (ISS-0273). None when no one holds it."""
    if task is None:
        return None
    if task.assigned_user_id:
        ids = {task.assigned_user_id}
    elif task.assigned_role in POOL_ROLES:
        from app.core.access_scope import role_holder_ids
        ids = set((await role_holder_ids(
            db, (task.assigned_role,), approvers=(task.type or "").startswith("approve"),
        )).get(task.assigned_role, ()))
    else:
        return None
    if not ids:
        return None
    names = {uid: n for uid, n in (await db.execute(
        select(User.id, User.full_name).where(User.id.in_(ids)))).all()}
    stand_in_ids = await active_delegate_ids(db, ids)
    stand_ins: dict = {}
    if stand_in_ids:
        snames = {uid: n for uid, n in (await db.execute(
            select(User.id, User.full_name).where(User.id.in_(set(stand_in_ids.values()))))).all()}
        stand_ins = {uid: snames.get(sid) for uid, sid in stand_in_ids.items()}
    if task.assigned_user_id:
        return _approver_label(names.get(task.assigned_user_id), stand_ins.get(task.assigned_user_id))
    holders = sorted((uid for uid in ids if names.get(uid)), key=lambda uid: names[uid].lower())
    if not holders:
        return None
    shown = ", ".join(_approver_label(names[uid], stand_ins.get(uid)) for uid in holders[:_POOL_NAMES_SHOWN])
    extra = len(holders) - _POOL_NAMES_SHOWN
    return f"{shown} +{extra}" if extra > 0 else shown


async def enrich_current_step(db: AsyncSession, doc_type: str, items: list,
                              token: str | None = None) -> None:
    """Set `.current_step` on each item: a dict for items awaiting approval
    (submitted / in_review) with an open approval task, else None. Mutates
    items in place. One batched task query +
    one batched user-name query (no N+1), plus one holder query when a
    role-pool step is open. With the caller's token the label is
    the step's configured name (see _configured_steps)."""
    for it in items:
        it.current_step = None

    awaiting = [it for it in items if getattr(it, "status", None) in AWAITING_APPROVAL]
    if not awaiting:
        return

    ids = [it.id for it in awaiting]
    task_type = f"approve_{doc_type}"
    rows = (await db.execute(
        select(Task).where(
            Task.document_type == doc_type,
            Task.type == task_type,
            Task.is_completed == False,  # noqa: E712
            Task.document_id.in_(ids),
        # id breaks created_at ties the same way status_step_sort_keys does,
        # so the step shown and the step the list is sorted by are one task.
        ).order_by(Task.created_at.asc(), Task.id.asc())
    )).scalars().all()

    task_by_doc: dict = {}
    for t in rows:
        task_by_doc.setdefault(t.document_id, t)  # earliest open task wins

    pool_roles = {t.assigned_role for t in task_by_doc.values()
                  if not t.assigned_user_id and t.assigned_role in POOL_ROLES}
    holders_by_role: dict = {}
    if pool_roles:
        from app.core.access_scope import role_holder_ids
        # Approval tasks only: name the people the engine accepts (ISS-0391).
        holders_by_role = await role_holder_ids(db, tuple(sorted(pool_roles)), approvers=True)

    user_ids = {t.assigned_user_id for t in task_by_doc.values() if t.assigned_user_id}
    for holders in holders_by_role.values():
        user_ids |= holders
    name_by_user: dict = {}
    if user_ids:
        urows = (await db.execute(
            select(User.id, User.full_name).where(User.id.in_(user_ids))
        )).all()
        name_by_user = {uid: name for uid, name in urows}

    # Who is standing in for each assigned approver today, if anyone. One
    # batched active_delegate_ids query for every unique approver on the page
    # (not one query per approver — see delegation.py's ⚠️ EPMS-ONLY note);
    # their names are then resolved in a single batched query too, not one
    # per stand-in.
    stand_in_id_by_user: dict = await active_delegate_ids(db, user_ids)

    stand_in_names: dict = {}
    if stand_in_id_by_user:
        wanted_ids = set(stand_in_id_by_user.values())
        srows = (await db.execute(
            select(User.id, User.full_name).where(User.id.in_(wanted_ids))
        )).all()
        name_by_stand_in_id = {uid: name for uid, name in srows}
        stand_in_names = {
            uid: name_by_stand_in_id.get(sid) for uid, sid in stand_in_id_by_user.items()
        }

    configured: dict = {}
    if token:
        sem = asyncio.Semaphore(10)
        docs = [it for it in awaiting if it.id in task_by_doc]
        all_steps = await asyncio.gather(*(_configured_steps(doc_type, it.id, token, sem) for it in docs))
        for it, steps in zip(docs, all_steps):
            label = configured_label(steps, getattr(it, "approval_step_idx", None),
                                     task_by_doc[it.id].assigned_role)
            if label:
                configured[it.id] = label

    def _pool_label(role: str) -> str | None:
        """"Raghul" for a one-holder post; "Ji, Monga, Sun +5" for a wide pool;
        None when the post has no holder (the document waits for one, §3.3)."""
        holders = sorted(
            (uid for uid in holders_by_role.get(role, ()) if name_by_user.get(uid)),
            key=lambda uid: name_by_user[uid].lower(),
        )
        if not holders:
            return None
        shown = ", ".join(
            _approver_label(name_by_user[uid], stand_in_names.get(uid))
            for uid in holders[:_POOL_NAMES_SHOWN]
        )
        extra = len(holders) - _POOL_NAMES_SHOWN
        return f"{shown} +{extra}" if extra > 0 else shown

    for it in awaiting:
        t = task_by_doc.get(it.id)
        if t is None:
            continue
        if t.assigned_user_id:
            approver = _approver_label(
                name_by_user.get(t.assigned_user_id),
                stand_in_names.get(t.assigned_user_id),
            )
        elif t.assigned_role in POOL_ROLES:
            approver = _pool_label(t.assigned_role)
        else:
            approver = None
        it.current_step = {
            "role": t.assigned_role,
            "label": configured.get(it.id) or role_label(t.assigned_role),
            "approver_name": approver,
            "since": t.created_at,
        }
