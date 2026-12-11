"""Role-based document visibility scope builder for EPMS list endpoints.

Visibility rules:
  requester          → own PRs + linked POs / GRs / Invoices / PAs
  dept_manager /
  dept_admin         → department's PRs + linked POs / GRs / Invoices / PAs
  gm / opm           → mapped departments' PRs + linked chain
  all other roles    → unrestricted (see everything)

Multi-role users: the JWT carries only the user's single base role. Special roles
(procurement_manager, gm, opm, finance_manager, vendor_manager, finance_bp) are
ADDITIONAL roles held in identity's user_roles table (same physical DB — phase 3
retired the old CompanyConfig.role_management assignments). If a user holds ANY
unrestricted special role, they get unrestricted scope regardless of their base role.
"""
import uuid
from typing import Optional

import sqlalchemy as sa
from sqlalchemy import and_, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import Select

from app.core.delegation import active_delegator_ids, delegated_broadcast_roles
from app.models.agreement import PurchaseAgreement
from app.models.cost_center import CostCenter
from app.models.pr import PurchaseRequest
from app.models.po import PurchaseOrder
from app.crud.pa_links import po_ids_of_pa, po_ids_of_pas
from app.models.pa import PaymentApplication
from app.models.task import Task
from app.models.user import User


# Approval steps that always name a PERSON (approval-api engine.py
# resolve_step_assignment): the department's manager or director, the
# requester's supervisor. An open approve task carrying one of these roles with
# nobody assigned is an anomaly (its user was deleted, a legacy row), not a
# pool — it must not open the document to every holder company-wide.
_PERSONAL_STEP_ROLES = frozenset({"dept_manager", "director", "supervisor"})


def _own_pool_roles(codes: set[str]) -> set[str]:
    """Roles whose ROLE-addressed approval tasks (assigned_user_id NULL) are
    this user's, out of every role they hold — what the Task Inbox matches
    (crud/task.py get_for_role). GM / OPM needs no routing lookup here: the
    engine already resolved the department's routing when it wrote the task, so
    assigned_role is the concrete "gm" or "opm", never "gm_or_opm"."""
    return set(codes) - _PERSONAL_STEP_ROLES


async def _open_task_doc_ids(
    db: AsyncSession, own_user_id: uuid.UUID, task_user_ids: set[uuid.UUID], doc_type: str,
    pool_roles: set[str] | None = None,
) -> Select:
    """Doc ids the viewer, or a delegator standing behind them, has an OPEN
    (uncompleted) task assigned for. OR-ing this into the visibility scope
    keeps task assignment and document visibility consistent: if you are
    asked to approve a document, you can open it — even when approval routing
    lands outside your normal department/cost-center scope (e.g. a PR whose
    creator has no department, escalated to a fallback approver).

    `task_user_ids` is the viewer PLUS anyone currently delegating to them
    (`own_user_id` is always a member of it). The VIEWER's own tasks match
    every task type, exactly as before delegation existed. The DELEGATED
    portion — tasks belonging to someone else in the set — is restricted to
    approve% only: delegation covers approval decisions, not a delegator's
    other open workload (create_po, create_pa, match_invoice,
    acknowledge_gr, ...). Before this restriction existed here, a delegate
    gained read access to any document where the delegator merely held a
    non-approval task — inconsistent with the same "approval tasks only"
    restriction already enforced in app/crud/task.py, app/crud/dashboard.py,
    and both expense-api sibling delegation arms.

    Also widens ROLE-POOL tasks (assigned_user_id IS NULL, assigned_role in
    the delegator's broadcast roles) — mirrors app/crud/task.py::get_for_role,
    which already surfaces these tasks in the delegate's inbox. Before this
    arm existed, a delegate covering a role-pool approver (e.g. the
    finance_manager step of an agreement workflow) saw the approve task in
    their inbox but could not open the document itself.

    `pool_roles` (_own_pool_roles) adds the viewer's OWN role-pool approval
    tasks (ISS-0366, EPMS.md §1.3): GM / OPM steps are always pools, and a PO
    with no PR has no department to be visible through, so its approver had the
    task and got 404. approve% only — other pools (create_pa on "requester",
    create_po …) are work lists, not a reason to open the document to every
    holder of the role.
    """
    delegator_ids = task_user_ids - {own_user_id}
    own = Task.assigned_user_id == own_user_id
    if pool_roles:
        own = or_(own, and_(
            Task.type.like("approve%"),
            Task.assigned_user_id.is_(None),
            Task.assigned_role.in_(pool_roles),
        ))
    if delegator_ids:
        own = or_(own, and_(
            Task.type.like("approve%"), Task.assigned_user_id.in_(delegator_ids),
        ))
        deleg_roles = await delegated_broadcast_roles(db, delegator_ids)
        if deleg_roles:
            own = or_(own, and_(
                Task.type.like("approve%"),
                Task.assigned_user_id.is_(None),
                Task.assigned_role.in_(deleg_roles),
            ))
    return select(Task.document_id).where(
        own,
        Task.document_type == doc_type,
        Task.is_completed.is_(False),
    )


async def _task_chain_pr_ids(
    db: AsyncSession, own_user_id: uuid.UUID, task_user_ids: set[uuid.UUID],
    pool_roles: set[str] | None = None,
) -> Select:
    """PR ids reachable from any of `task_user_ids`'s open tasks, walking UP the
    chain so document-chain navigation never 404s: a PR task → the PR; a PO task
    → its parent PR; a PA task → PA→PO→parent PR. (You can see a PO you must
    approve, so you can open the PR it came from.)"""
    po_from_pa = po_ids_of_pas(
        await _open_task_doc_ids(db, own_user_id, task_user_ids, "pa", pool_roles))
    return (await _open_task_doc_ids(db, own_user_id, task_user_ids, "pr", pool_roles)).union(
        select(PurchaseOrder.pr_id).where(
            PurchaseOrder.id.in_(await _open_task_doc_ids(db, own_user_id, task_user_ids, "po", pool_roles)),
            PurchaseOrder.pr_id.isnot(None)),
        select(PurchaseOrder.pr_id).where(
            PurchaseOrder.id.in_(po_from_pa), PurchaseOrder.pr_id.isnot(None)),
    )


async def _task_chain_po_ids(
    db: AsyncSession, own_user_id: uuid.UUID, task_user_ids: set[uuid.UUID],
    pool_roles: set[str] | None = None,
) -> Select:
    """PO ids reachable from `task_user_ids`'s open tasks: a PO task → the PO; a
    PA task → its parent PO."""
    po_from_pa = po_ids_of_pas(
        await _open_task_doc_ids(db, own_user_id, task_user_ids, "pa", pool_roles))
    return (await _open_task_doc_ids(db, own_user_id, task_user_ids, "po", pool_roles)).union(po_from_pa)


async def _task_chain_agreement_ids(
    db: AsyncSession, own_user_id: uuid.UUID, task_user_ids: set[uuid.UUID],
    pool_roles: set[str] | None = None,
) -> Select:
    """Agreement ids reachable from `task_user_ids`'s open PA-approval tasks.

    approval-api's `_routing_department_id` (engine.py) NOW reads the agreement's
    own `department_id` for an agreement PA, so routing and this scope agree on
    the common path. This fallback still earns its place for the cases where
    they cannot agree:

      * PAs routed BEFORE that fix — their open approve_pa tasks are already
        pinned to a manager of the CREATOR's department, and nothing re-routes
        an in-flight document;
      * an agreement with no `department_id` at all, which still falls through
        to the routing user's own department.

    Without it the assigned approver gets the `approve_pa` task and can open the
    PA directly (the open-task shortcut in `is_pa_visible`), but it never appears
    in their PA list. Mirrors `_task_chain_po_ids`, which is exactly why PO-based
    PAs never had this hole."""
    return select(PaymentApplication.agreement_id).where(
        PaymentApplication.id.in_(await _open_task_doc_ids(db, own_user_id, task_user_ids, "pa", pool_roles)),
        PaymentApplication.agreement_id.isnot(None),
    )

# Roles whose scope is restricted to their department / own documents.
# Every role NOT in this set gets unrestricted visibility.
_RESTRICTED_ROLES = {"requester", "dept_manager", "dept_admin", "gm", "opm", "supervisor", "director"}


async def _user_dept_id(db: AsyncSession, user_id: uuid.UUID) -> uuid.UUID | None:
    row = (await db.execute(select(User.department_id).where(User.id == user_id))).scalar_one_or_none()
    return row


async def _dept_cc_subq(dept_ids: list[uuid.UUID]):
    """Subquery: cost_center IDs for the given departments."""
    return select(CostCenter.id).where(CostCenter.department_id.in_(dept_ids))


async def is_pr_in_departments(
    db: AsyncSession,
    pr_id: uuid.UUID,
    dept_ids: set[uuid.UUID],
) -> bool:
    """True if this PR belongs to one of `dept_ids`.

    "Belongs to" uses exactly the two conditions `visible_pr_subquery` gives a
    dept_manager/dept_admin — charged to one of the departments' cost centers,
    or raised by one of their members — and nothing else. The task-chain and
    own-PR conditions OR-ed in there widen VISIBILITY on purpose (holding an
    approval task must not 404 you), but they are not statements about which
    department a requisition belongs to, so they must not travel into an
    authorisation gate: an approver routed a PR from another department would
    otherwise inherit the right to pay it.

    An empty `dept_ids` is False, never "matches everything" — a caller with no
    department administers nothing.
    """
    if not dept_ids:
        return False
    hit = (await db.execute(
        select(PurchaseRequest.id).where(
            PurchaseRequest.id == pr_id,
            or_(
                PurchaseRequest.cost_center_id.in_(
                    select(CostCenter.id).where(CostCenter.department_id.in_(dept_ids))),
                PurchaseRequest.created_by.in_(
                    select(User.id).where(User.department_id.in_(dept_ids))),
            ),
        ).limit(1)
    )).scalar_one_or_none()
    return hit is not None


async def _mapped_dept_ids(db: AsyncSession, role: str) -> list[uuid.UUID]:
    """Return department IDs whose gm_or_opm step routes to this role.

    Reads approval-api's approval_dept_routing (same physical DB, read-only —
    epms never writes it; Portal → Approval Routing is the only writer). This is
    the single source of truth for dept routing since the phase-3 migration;
    company_config.dept_gm_opm_mapping is a frozen snapshot kept for rollback.

    A department with NO routing row at all (e.g. one mdm-api just created —
    nothing writes approval_dept_routing for it; only seed_routing.py at seed
    time and Portal's PUT /routing ever insert rows) is treated as if it were
    'gm', via COALESCE. This matches the approval engine's own fallback
    (approval-api/app/crud/engine.py: `dept_gm_opm.get(str(dept_id), "gm")`,
    used at the PR/PO/PA routing steps) — a department with no row is routed to
    GM for approval, so GM must also be able to see it here. Before this fix
    the query read approval_dept_routing alone (no departments join), so a
    dept with no row was invisible to GM despite the engine routing its
    approval there — a new-department blind spot for GM.

    ⚠️ SIBLING COPY: expense-api/app/api/v1/invoice_list.py's gm/opm dept_ids
    block (~line 130) is a structural copy of this query — this file is the
    "reference implementation" its own comment names. If you change this
    query's semantics, change that one too (this codebase has been bitten
    before by a sibling copy drifting out of sync — see identity's email.py).
    """
    # 不过滤 d.is_active —— 这是有意的,别"顺手补上":
    # 旧的 JSONB 实现和 engine.py 的 .get(dept, "gm") 都不看部门是否停用。
    # 加上它会让**停用部门的在途单据对 GM 消失**(部门重组但 PO/发票未结时会真的发生),
    # 而 expense-api 那侧没有 task-chain 兜底,GM 会完全瞎掉。宁可让 GM 多看见已停用
    # 部门的遗留单据(旧代码一直如此,无害),也不要让他看不见还需要他处理的单据。
    rows = (await db.execute(text(
        "SELECT d.id FROM departments d "
        "LEFT JOIN approval_dept_routing r ON r.dept_id = d.id "
        "WHERE COALESCE(r.gm_or_opm, 'gm') = :r"),
        {"r": role},
    )).scalars().all()
    return list(rows)


async def _director_dept_ids(db: AsyncSession, user_id: uuid.UUID) -> list[uuid.UUID]:
    """Return department IDs for which this user is the mapped director.

    Same source/ownership rules as _mapped_dept_ids above.
    """
    rows = (await db.execute(
        text("SELECT dept_id FROM approval_dept_routing WHERE director_user_id = :u"),
        {"u": str(user_id)},
    )).scalars().all()
    return list(rows)


async def _effective_role_codes(
    db: AsyncSession,
    base_role: str,
    user_id: uuid.UUID,
) -> set[str]:
    """Return the full set of active role codes for a user.

    The JWT base role plus any ADDITIONAL roles from identity's user_roles
    (same physical DB — read directly, no HTTP). Replaces the retired
    company_config.role_management assignments (phase 3).
    """
    codes: set[str] = {base_role} if base_role else set()
    rows = (await db.execute(sa.text(
        "SELECT role_code FROM user_roles WHERE user_id = :u"), {"u": str(user_id)})).scalars().all()
    codes.update(rows)

    uid_str = str(user_id)
    # director/supervisor derivation is unrelated to role_management/user_roles.
    # director now sourced from approval-api's approval_dept_routing.director_user_id
    # (same physical DB, read-only — epms never writes it), matching _director_dept_ids
    # above; company_config.dept_director_mapping is a frozen snapshot no longer read
    # here (nothing writes it anymore since Portal → Approval Routing moved to the
    # new table — phase 3). supervisor stays on User.supervisor_id.
    is_director = (await db.execute(sa.text(
        "SELECT 1 FROM approval_dept_routing WHERE director_user_id = :u LIMIT 1"),
        {"u": uid_str})).scalar_one_or_none()
    if is_director is not None:
        codes.add("director")
    is_supervisor = (await db.execute(
        select(User.id).where(User.supervisor_id == user_id).limit(1)
    )).scalar_one_or_none()
    if is_supervisor is not None:
        codes.add("supervisor")
    return codes


async def approver_role_codes(
    db: AsyncSession, base_role: str, user_id: uuid.UUID, codes: set[str],
) -> set[str]:
    """`codes` (from _effective_role_codes) without Finance BP when the user
    holds it only as PRIMARY role. Use it for role-pool APPROVAL tasks only.

    Only users granted Finance BP as an additional role approve as Finance BP
    (PORTAL.md 4.2); the engine refuses the others (approval-api
    workflow._post_holders), so they must get no approval task and no Approve
    button (ISS-0391). Everything else the role gives them is unchanged.
    """
    if base_role != "finance_bp":
        return codes
    granted = (await db.execute(sa.text(
        "SELECT 1 FROM user_roles WHERE user_id = :u AND role_code = 'finance_bp' LIMIT 1"),
        {"u": str(user_id)})).scalar_one_or_none()
    return codes if granted is not None else codes - {"finance_bp"}


_POST_CODES = ("gm", "opm", "finance_manager", "procurement_manager", "vendor_manager", "finance_bp",
               "finance_director")


async def role_holder_ids(
    db: AsyncSession,
    codes: tuple[str, ...] = _POST_CODES,
    *,
    approvers: bool = False,
) -> dict[str, set[uuid.UUID]]:
    """code -> set of active user ids holding that role.

    A post can be held as a PRIMARY role (users.role) or an ADDITIONAL role
    (identity's user_roles, same physical DB) — both count. Mirrors
    approval-api's workflow._post_holders pattern. Used by po.py/pr.py's
    approval auto-skip logic (replaces the retired single
    company_config.role_management.<role>_user_id fields — phase 3).

    `approvers=True` answers "who can approve at this post": a primary-only
    Finance BP is left out (see approver_role_codes, ISS-0391).
    """
    primary = [c for c in codes if not (approvers and c == "finance_bp")]
    rows = (await db.execute(sa.text(
        "SELECT role AS code, id::text AS uid FROM users WHERE role = ANY(:primary) AND is_active "
        "UNION ALL "
        "SELECT ur.role_code, ur.user_id::text FROM user_roles ur "
        " JOIN users u ON u.id = ur.user_id "
        " WHERE ur.role_code = ANY(:codes) AND u.is_active"),
        {"codes": list(codes), "primary": primary})).all()
    out: dict[str, set[uuid.UUID]] = {}
    for code, uid in rows:
        out.setdefault(code, set()).add(uuid.UUID(uid))
    return out


async def _has_unrestricted_special_role(
    db: AsyncSession,
    base_role: str,
    user_id: uuid.UUID,
) -> bool:
    """Return True if any of the user's active roles is unrestricted."""
    codes = await _effective_role_codes(db, base_role, user_id)
    return any(c not in _RESTRICTED_ROLES for c in codes)


async def _wide_view_keys(
    db: AsyncSession,
    base_role: str,
    codes: set[str],
) -> set[str]:
    """Which of view_pr / view_gr the user's UNRESTRICTED roles themselves grant.

    "All" scope is only ever all-of-what-that-role-may-view (PRD §1.3: "All PRs,
    provided the role has View PR"). Payment Officer is unrestricted but holds
    neither View PR nor View GR, so it must not lift a Requester's "Own" scope
    on those two documents (ISS-0155) — it still widens PO / Invoice / PA, which
    it does hold and needs to pay. A view key granted only by a restricted role
    (Requester's own View PR) is not "all"; it is that role's restricted scope.
    """
    if base_role == "system_admin":
        return {"view_pr", "view_gr"}
    wide = [c for c in codes if c not in _RESTRICTED_ROLES]
    if not wide:
        return set()
    rows = (await db.execute(sa.text(
        "SELECT permission_key FROM role_permissions "
        " WHERE role_code = ANY(:c) AND permission_key IN ('view_pr', 'view_gr') "
        "UNION "
        "SELECT permission_key FROM role_permission_locks "
        " WHERE role_code = ANY(:c) AND permission_key IN ('view_pr', 'view_gr')"),
        {"c": wide})).scalars().all()
    return set(rows)


async def _effective_permissions(
    db: AsyncSession,
    base_role: str,
    user_id: uuid.UUID,
) -> dict[str, bool]:
    """Union of all permissions across the user's roles.

    Reads identity's matrix directly via the shared authz package (same
    physical DB — no HTTP, no token). Phase 1's authz_client (HTTP + cache +
    outage fallback + write-through mirror) existed only because this pure-DB
    call chain had no token to call identity with; that whole apparatus is
    gone — a DB outage is the only thing that can stop this now, and that
    stops everything anyway.
    """
    from uniops_authz import effective_permissions
    return await effective_permissions(db, user_id, base_role)


# ── Public helpers ─────────────────────────────────────────────────────────────

async def visible_pr_subquery(
    db: AsyncSession,
    user: dict,
    codes: set[str] | None = None,
    task_user_ids: set[uuid.UUID] | None = None,
    pool_roles: set[str] | None = None,
) -> Optional[Select]:
    """Return a scalar subquery of visible PR ids, or None (= no filter = all).

    Multi-role users: visibility is the UNION of every role the user holds
    (JWT base role + ADDITIONAL roles in identity's user_roles). Two cases:

      • If ANY held role is unrestricted (procurement_manager, finance_manager,
        …), the user gets full visibility (None) regardless of the others.
      • Otherwise the user's scope is the OR of every RESTRICTED role's own
        scope. This is what lets a user who is BOTH Department Manager AND GM
        (hanchenggang) see their own department's PRs *and* the PRs of the
        departments their GM role covers — before this, the function branched
        on the single JWT base role and silently dropped the second role's
        scope (a dept_manager+gm saw only their department). gm/dept_manager
        are both RESTRICTED, so the unrestricted shortcut above never rescued
        this multi-restricted-role case.

    Per-role scope is unchanged from the previous single-role branches; they
    are just OR-ed together here instead of being selected by base role.

    `codes` lets `build_scope` share one `_effective_role_codes` resolution
    with `visible_agreement_subquery` instead of each independently re-running
    the same three queries. Pass None to resolve independently.

    `task_user_ids` lets `build_scope` share one `active_delegator_ids`
    resolution the same way — the viewer plus anyone currently delegating
    their approvals to them, fed into the task-chain helpers only. Pass None
    to resolve independently.

    `pool_roles` = the roles whose pool approval tasks are the viewer's
    (_own_pool_roles). Separate from `codes` because build_scope narrows those
    to the restricted roles; a task counts whichever role it came through.
    """
    role = user.get("role", "")
    user_id = uuid.UUID(user["sub"])
    if codes is None:
        codes = await _effective_role_codes(db, role, user_id)
    if task_user_ids is None:
        task_user_ids = {user_id} | await active_delegator_ids(db, user_id)

    # Any unrestricted role → full visibility.
    if any(c not in _RESTRICTED_ROLES for c in codes):
        return None  # unrestricted

    # Union of scopes across every restricted role the user actually holds.
    if pool_roles is None:
        pool_roles = _own_pool_roles(codes)
    task_pr = await _task_chain_pr_ids(db, user_id, task_user_ids, pool_roles)
    # task-chain is always OR-ed in: if you hold an open approval task for a PR
    # (routing may land it outside your dept/cost-center scope), you can see it.
    conds = [PurchaseRequest.id.in_(task_pr)]
    # Named as the PR's service owner → you can see it, whatever role you hold
    # and whatever department it is charged to. Same reasoning as the task-chain
    # condition above and OR-ed in for the same reason: owner_id is a
    # PER-DOCUMENT assignment, and the owner is asked to confirm the receipt on
    # this PR (crud.pr_owner). A service PR raised by one department for an
    # owner in another would otherwise 404 for the very person chased about it —
    # and not only once the task exists: the owner has to be able to open the PO
    # and create the GR *before* the completion date passes.
    #
    # NOT reflected in scoped_department_ids below, exactly like the task-chain
    # condition: that helper answers "which DEPARTMENTS is this viewer scoped
    # to" for the list filters, and a single owned document is not a department.
    # Also not admissible in `is_pr_in_departments` — that is an authorisation
    # gate, and this is visibility.
    conds.append(PurchaseRequest.owner_id == user_id)
    cc_dept_ids: set[uuid.UUID] = set()       # cost-center oversight (dept_manager/gm/opm/director)
    creator_dept_ids: set[uuid.UUID] = set()  # creator's-department membership (dept_manager/director)

    if "requester" in codes:
        conds.append(PurchaseRequest.created_by == user_id)

    if codes & {"dept_manager", "dept_admin"}:
        # A dept_manager sees PRs charged to their department's cost centers
        # (budget oversight) OR raised by a member of their department. (b) is
        # required to match approval routing: the engine assigns approve_pr by
        # the *requester's* department (approval-api _get_dept_manager_id), so
        # without it a manager gets the inbox task but 404s on GET /pr/{id} when
        # the PR is charged to a cost center outside their dept (PR-20260620-0001).
        dept_id = await _user_dept_id(db, user_id)
        if dept_id:
            cc_dept_ids.add(dept_id)
            creator_dept_ids.add(dept_id)

    for gm_role in ("gm", "opm"):
        if gm_role in codes:
            cc_dept_ids.update(await _mapped_dept_ids(db, gm_role))

    if "director" in codes:
        for d in await _director_dept_ids(db, user_id):
            cc_dept_ids.add(d)
            creator_dept_ids.add(d)

    if "supervisor" in codes:
        reports = select(User.id).where(User.supervisor_id == user_id)
        conds.append(PurchaseRequest.created_by.in_(reports))

    if cc_dept_ids:
        conds.append(PurchaseRequest.cost_center_id.in_(
            select(CostCenter.id).where(CostCenter.department_id.in_(cc_dept_ids))))
    if creator_dept_ids:
        conds.append(PurchaseRequest.created_by.in_(
            select(User.id).where(User.department_id.in_(creator_dept_ids))))

    return select(PurchaseRequest.id).where(or_(*conds))


async def scoped_department_ids(
    db: AsyncSession,
    user: dict,
) -> Optional[set[uuid.UUID]]:
    """Department IDs whose PRs the user's scope covers, or None = unrestricted
    (may see every department).

    This is the department-level projection of `visible_pr_subquery`: the two MUST
    agree on which departments a user is scoped to, because this powers the PR
    list's Department filter and Requester picker — dropdowns that should offer
    exactly the departments/requesters whose PRs the list will actually return.
    Before this helper existed the frontend guessed (a hard-coded company-wide
    role set + the viewer's single JWT department_id), which under-scoped a
    Director to his own primary department and over-scoped a GM to all requesters.

    Mirror of `visible_pr_subquery`'s dept resolution, role-for-role:
      • any unrestricted role that holds View PR → None (all departments)
      • requester / dept_manager / dept_admin → own department
      • gm / opm → `_mapped_dept_ids`
      • director → `_director_dept_ids`
      • supervisor → the departments of their direct reports
    Keep this in lock-step with `visible_pr_subquery` above.
    """
    role = user.get("role", "")
    user_id = uuid.UUID(user["sub"])
    codes = await _effective_role_codes(db, role, user_id)

    # Same test build_scope uses for pr_subq: an unrestricted role counts only
    # if it holds View PR itself (ISS-0155).
    if "view_pr" in await _wide_view_keys(db, role, codes):
        return None  # unrestricted

    dept_ids: set[uuid.UUID] = set()

    # requester/dept_manager/dept_admin are all keyed off the user's own
    # department (a requester can raise for other departments, but their own is
    # the natural default for the picker; pure requesters don't see it anyway).
    if codes & {"requester", "dept_manager", "dept_admin"}:
        own = await _user_dept_id(db, user_id)
        if own:
            dept_ids.add(own)

    for gm_role in ("gm", "opm"):
        if gm_role in codes:
            dept_ids.update(await _mapped_dept_ids(db, gm_role))

    if "director" in codes:
        dept_ids.update(await _director_dept_ids(db, user_id))

    if "supervisor" in codes:
        rows = (await db.execute(
            select(User.department_id).where(
                User.supervisor_id == user_id,
                User.department_id.isnot(None),
            ).distinct()
        )).scalars().all()
        dept_ids.update(rows)

    return dept_ids


async def visible_po_subquery(
    db: AsyncSession,
    user: dict,
    pr_subq: Optional[Select],
    task_user_ids: set[uuid.UUID] | None = None,
    codes: set[str] | None = None,
    pool_roles: set[str] | None = None,
) -> Optional[Select]:
    """Return a scalar subquery of visible PO ids, or None (= no filter).

    `task_user_ids` lets `build_scope` share one `active_delegator_ids`
    resolution across all three visibility subqueries. Pass None to resolve
    independently.

    `codes` = every role the user holds (primary + additional). The Requester
    rule (own direct POs) applies when Requester is any of them, as for PRs
    (ISS-0282, EPMS.md §1.3 multi-role rule: the union of the restricted
    roles' scopes). Without it only the primary role is looked at.

    `pool_roles`: see visible_pr_subquery.
    """
    role = user.get("role", "")
    user_id = uuid.UUID(user["sub"])

    if pr_subq is None:
        return None  # unrestricted
    if task_user_ids is None:
        task_user_ids = {user_id} | await active_delegator_ids(db, user_id)

    if pool_roles is None:
        pool_roles = _own_pool_roles(codes if codes is not None else {role})
    task_po = await _task_chain_po_ids(db, user_id, task_user_ids, pool_roles)

    if "requester" in (codes if codes is not None else {role}):
        # POs linked to requester's PRs, POs they created, or POs assigned to them.
        return select(PurchaseOrder.id).where(
            or_(
                PurchaseOrder.pr_id.in_(pr_subq),
                PurchaseOrder.created_by == user_id,
                PurchaseOrder.id.in_(task_po),
            )
        )

    # dept_manager / gm / opm: POs linked to their PRs, plus any assigned to them.
    return select(PurchaseOrder.id).where(
        or_(PurchaseOrder.pr_id.in_(pr_subq), PurchaseOrder.id.in_(task_po))
    )


async def visible_agreement_subquery(
    db: AsyncSession,
    user: dict,
    codes: set[str] | None = None,
    task_user_ids: set[uuid.UUID] | None = None,
) -> Optional[Select]:
    """Return a scalar subquery of visible purchase_agreement ids, or None (=
    unrestricted).

    Agreements have no PR/PO chain to walk (they ARE the authorisation, not
    something raised from one) but they do carry their own `department_id`
    directly, plus `created_by` / `owner_id`. This mirrors
    `visible_pr_subquery`'s department-oversight model role-for-role, just
    resolved straight off the agreement row instead of through a cost-center
    join:
      • any unrestricted role → None (all agreements)
      • ALWAYS OR-ed in         → agreements of any PA the caller holds an open
                                  approve_pa task for (see _task_chain_agreement_ids
                                  — approval routing can diverge from the
                                  agreement's own department)
      • requester              → agreements they created or are the named owner of
      • dept_manager/dept_admin → agreements in their own department
      • gm / opm                → agreements in their mapped departments
      • director                → agreements in their directed departments
      • supervisor               → agreements created by a direct report

    `codes` lets `build_scope` resolve `_effective_role_codes` ONCE and share
    it with `visible_pr_subquery` instead of this function re-running the same
    three queries (user_roles / approval_dept_routing / supervisor check) a
    second time on every PR/PO/GR/invoice/PA list or detail request. Pass None
    to resolve independently (kept for any caller outside build_scope).

    `task_user_ids` lets `build_scope` share one `active_delegator_ids`
    resolution the same way. Pass None to resolve independently.
    """
    role = user.get("role", "")
    user_id = uuid.UUID(user["sub"])
    if codes is None:
        codes = await _effective_role_codes(db, role, user_id)
    if task_user_ids is None:
        task_user_ids = {user_id} | await active_delegator_ids(db, user_id)

    if any(c not in _RESTRICTED_ROLES for c in codes):
        return None  # unrestricted

    task_agr = await _task_chain_agreement_ids(
        db, user_id, task_user_ids, _own_pool_roles(codes))
    # task-chain is always OR-ed in, unconditional on which restricted role(s)
    # the caller holds — mirrors visible_pr_subquery's task_pr / the PO side's
    # task_po baked into visible_po_subquery.
    conds = [PurchaseAgreement.id.in_(task_agr)]
    # …and an open task on the AGREEMENT ITSELF (approve_agr from the approval
    # engine, confirm_period from the recurring schedule). Without it, a
    # restricted approver routed an agreement outside their own department —
    # or whoever must confirm a period on one — holds a task for a document
    # their scope hides. Task assignment and visibility must not disagree.
    #
    # Deliberately NOT _open_task_doc_ids: that helper matches
    # assigned_user_id only, and agreement tasks are frequently ROLE
    # broadcasts (create_confirm_task falls back to assigned_role with
    # assigned_user_id NULL when no single owner resolves). Matching the
    # caller's effective role codes — the same `codes` this function already
    # resolved, primary role union user_roles grants — is what makes "holds
    # the task" mean here exactly what it means in _confirm_assignee.
    #
    # `agr_delegator_ids` widens the personal-assignee half the same way
    # `_open_task_doc_ids` does elsewhere: approve_agr (e.g. dept_manager's
    # step) is pinned to a single user — see approval-api engine.py — and
    # `_task_chain_agreement_ids` above only walks PA tasks, never "agr"
    # tasks directly, so this block is the ONLY place a delegate can reach a
    # delegator's pinned approve_agr task. Restricted to approve%: delegation
    # covers approval decisions only, never confirm_period or any other
    # agreement task type the delegator might hold.
    agr_delegator_ids = task_user_ids - {user_id}
    own_agr = or_(Task.assigned_user_id == user_id,
                   and_(Task.assigned_user_id.is_(None), Task.assigned_role.in_(codes)))
    if agr_delegator_ids:
        own_agr = or_(own_agr, and_(
            Task.type.like("approve%"), Task.assigned_user_id.in_(agr_delegator_ids)))
        # Role-pool half of the delegated arm, mirroring the pinned half just
        # above: approve_agr can ALSO be a broadcast (assigned_user_id NULL,
        # assigned_role = e.g. 'finance_manager') at other steps of the same
        # agreement workflow — see delegated_broadcast_roles' docstring for
        # why this must never be folded into `codes` (that would hand the
        # delegate the delegator's entire company-wide scope).
        deleg_roles = await delegated_broadcast_roles(db, agr_delegator_ids)
        if deleg_roles:
            own_agr = or_(own_agr, and_(
                Task.type.like("approve%"),
                Task.assigned_user_id.is_(None),
                Task.assigned_role.in_(deleg_roles),
            ))
    own_agr_tasks = select(Task.document_id).where(
        Task.document_type == "agr",
        Task.is_completed.is_(False),
        own_agr,
    )
    conds.append(PurchaseAgreement.id.in_(own_agr_tasks))
    if "requester" in codes:
        conds.append(PurchaseAgreement.created_by == user_id)
        conds.append(PurchaseAgreement.owner_id == user_id)

    dept_ids: set[uuid.UUID] = set()
    if codes & {"dept_manager", "dept_admin"}:
        own = await _user_dept_id(db, user_id)
        if own:
            dept_ids.add(own)
    for gm_role in ("gm", "opm"):
        if gm_role in codes:
            dept_ids.update(await _mapped_dept_ids(db, gm_role))
    if "director" in codes:
        dept_ids.update(await _director_dept_ids(db, user_id))
    if dept_ids:
        conds.append(PurchaseAgreement.department_id.in_(dept_ids))

    if "supervisor" in codes:
        reports = select(User.id).where(User.supervisor_id == user_id)
        conds.append(PurchaseAgreement.created_by.in_(reports))

    return select(PurchaseAgreement.id).where(or_(*conds))


async def visible_direct_pa_subquery(
    db: AsyncSession,
    user: dict,
    codes: set[str] | None = None,
    task_user_ids: set[uuid.UUID] | None = None,
) -> Optional[Select]:
    """Ids of the EPMS Direct PAs (source='direct') a restricted caller may see,
    or None (= unrestricted).

    A Direct PA has no PR/PO chain and no agreement to inherit a scope from; it
    names its own department on the header. Same department-oversight model as
    `visible_agreement_subquery`, resolved off that column:
      • any unrestricted role → None
      • ALWAYS               → its creator; anyone holding an open task on it
                               (pinned to them or a delegator, or a role pool
                               they belong to — the pa_dir chain's default
                               steps are role pools)
      • dept_manager/dept_admin → PAs charged to their own department
      • gm / opm                → PAs charged to their mapped departments
      • director                → PAs charged to their directed departments
      • supervisor              → PAs raised by a direct report
    A requester sees only their own (and any they hold a task on).
    """
    role = user.get("role", "")
    user_id = uuid.UUID(user["sub"])
    if codes is None:
        codes = await _effective_role_codes(db, role, user_id)
    if task_user_ids is None:
        task_user_ids = {user_id} | await active_delegator_ids(db, user_id)
    if any(c not in _RESTRICTED_ROLES for c in codes):
        return None

    PA = PaymentApplication
    conds = [
        PA.created_by == user_id,
        PA.id.in_(await _open_task_doc_ids(db, user_id, task_user_ids, "pa")),
        PA.id.in_(select(Task.document_id).where(
            Task.document_type == "pa",
            Task.is_completed.is_(False),
            Task.assigned_user_id.is_(None),
            Task.assigned_role.in_(codes),
        )),
    ]
    dept_ids: set[uuid.UUID] = set()
    if codes & {"dept_manager", "dept_admin"}:
        own = await _user_dept_id(db, user_id)
        if own:
            dept_ids.add(own)
    for gm_role in ("gm", "opm"):
        if gm_role in codes:
            dept_ids.update(await _mapped_dept_ids(db, gm_role))
    if "director" in codes:
        dept_ids.update(await _director_dept_ids(db, user_id))
    if dept_ids:
        conds.append(PA.department_id.in_(dept_ids))
    if "supervisor" in codes:
        conds.append(PA.created_by.in_(select(User.id).where(User.supervisor_id == user_id)))
    return select(PA.id).where(PA.source == "direct", or_(*conds))


async def is_agreement_visible(db: AsyncSession, agreement_id: uuid.UUID, scope: dict) -> bool:
    """True if this agreement falls inside the caller's agr_subq (or the caller
    is unrestricted).

    The agreement module used to apply NO row scope at all: `visible_agreement_
    subquery` was written with a full department/owner/task model and then only
    ever consumed by the PA list. Every agreement endpoint answered on the
    permission key alone, so any holder of epms.agreement.read — the default
    matrix gives it to `requester` — could list, open, and (with
    epms.agreement.write, also a requester default) edit every agreement in the
    company, and raise a payment application against any of them.

    Read visibility and the ability to act on a document are the same question
    here: the agreement IS the authorisation for its payments.
    """
    # No view_* matrix key is consulted: agreements are gated on the dotted
    # permission epms.agreement.read at the endpoint's Depends(), not through
    # the Access Control Matrix's view_<doc> family. This function answers the
    # row question only.
    agr_subq = scope["agr_subq"]
    if agr_subq is None:
        return True  # unrestricted role
    row = (await db.execute(
        select(PurchaseAgreement.id)
        .where(PurchaseAgreement.id == agreement_id)
        .where(PurchaseAgreement.id.in_(agr_subq))
    )).scalar_one_or_none()
    return row is not None


async def is_pr_visible(db: AsyncSession, pr_id: uuid.UUID, scope: dict) -> bool:
    """True if the given PR id falls inside the user's pr_subq (or unrestricted)."""
    if not _scope_allows_view(scope, "view_pr"):
        return False
    pr_subq = scope["pr_subq"]
    if pr_subq is None:
        return True
    from app.models.pr import PurchaseRequest as _PR
    row = (await db.execute(
        select(_PR.id).where(_PR.id == pr_id).where(_PR.id.in_(pr_subq))
    )).scalar_one_or_none()
    return row is not None


async def _signoff_grants_po_visibility(
    db: AsyncSession, po_id: uuid.UUID, scope: dict,
) -> bool:
    """True if this user's part in the PO's sign-off entitles them to see it.

    NC-imported POs have no department and no PR, so the department-scoped
    po_subq never contains them — and OPM, the second signatory, is a
    RESTRICTED role. Without this, being asked to sign a PO and being able to
    open it were two different things: the task landed in the OPM's inbox and
    the link 404'd.

    Three ways in, all of them "you are actually part of this sign-off":
      - an open sign-off task addressed to you, either pinned or broadcast to a
        post you hold (the same match the Task Inbox makes, so inbox and
        document agree);
      - you already signed it — a signatory keeps access to what they signed;
      - you raised it.
    """
    user_id = scope["user_id"]
    codes = await _effective_role_codes(db, scope.get("role", ""), user_id)
    task = (await db.execute(
        select(Task.id).where(
            Task.document_type == "posign",
            Task.document_id == po_id,
            Task.is_completed.is_(False),
            sa.or_(
                Task.assigned_user_id == user_id,
                sa.and_(Task.assigned_user_id.is_(None),
                        Task.assigned_role.in_(list(codes) or [""])),
            ),
        ).limit(1)
    )).scalar_one_or_none()
    if task is not None:
        return True
    signed = (await db.execute(sa.text(
        "SELECT 1 FROM po_signoff_signatures WHERE po_id = :p AND signed_by = :u LIMIT 1"),
        {"p": str(po_id), "u": str(user_id)})).scalar_one_or_none()
    if signed is not None:
        return True
    raised = (await db.execute(
        select(PurchaseOrder.id).where(
            PurchaseOrder.id == po_id,
            PurchaseOrder.signoff_submitted_by == user_id,
        )
    )).scalar_one_or_none()
    return raised is not None


async def is_po_visible(db: AsyncSession, po_id: uuid.UUID, scope: dict) -> bool:
    """True if the given PO id falls inside the user's po_subq (or unrestricted)."""
    if not _scope_allows_view(scope, "view_po"):
        return False
    po_subq = scope["po_subq"]
    if po_subq is None:
        return True
    row = (await db.execute(
        select(PurchaseOrder.id).where(PurchaseOrder.id == po_id).where(PurchaseOrder.id.in_(po_subq))
    )).scalar_one_or_none()
    if row is not None:
        return True
    return await _signoff_grants_po_visibility(db, po_id, scope)


async def is_gr_visible(db: AsyncSession, gr, scope: dict) -> bool:
    """True if the given GR's po_id falls inside the user's gr_po_subq (or unrestricted)."""
    if not _scope_allows_view(scope, "view_gr"):
        return False
    po_subq = scope.get("gr_po_subq", scope["po_subq"])
    if po_subq is None:
        return True
    if gr.po_id is None:
        return False
    row = (await db.execute(
        select(PurchaseOrder.id).where(PurchaseOrder.id == gr.po_id).where(PurchaseOrder.id.in_(po_subq))
    )).scalar_one_or_none()
    return row is not None


# Default Freight PA chain roles — mirrors approval-api _WORKFLOW_DEFAULTS["pa_frt"].
_FREIGHT_CHAIN_DEFAULT = {"opm", "gm", "finance_manager", "finance_bp"}


async def sees_all_freight_pas(db: AsyncSession, scope: dict) -> bool:
    """May this caller see every Freight PA (source='freight')?

    A Freight PA has no PO and no agreement, so none of the department scopes
    apply to it. Its approvers are role pools — the default chain's OPM and GM
    are RESTRICTED roles here, and their approve_pa tasks are broadcast
    (assigned_user_id NULL), so the open-task shortcut never admits them.
    Without this they would get the task and 404 on the document. Admitted:
    unrestricted callers, epms.freight.manage holders, and anyone holding a
    role that is a step of the Freight PA chain as currently configured.
    """
    if not scope["restrict"]:
        return True
    from uniops_authz import has_permission, user_role_codes
    from app.models.config import CompanyConfig
    uid, role = scope["user_id"], scope["role"] or ""
    if await has_permission(db, uid, role, "epms.freight.manage"):
        return True
    cfg = (await db.execute(select(CompanyConfig).limit(1))).scalar_one_or_none()
    nodes = ((cfg.workflow_defs or {}).get("pa_frt") if cfg else None) or []
    chain = {n.get("role") for n in nodes if n.get("role")} or _FREIGHT_CHAIN_DEFAULT
    return bool(await user_role_codes(db, uid, role) & chain)


async def is_pa_visible(db: AsyncSession, pa, scope: dict) -> bool:
    """True if PA is in chain (po_subq/agr_subq) OR — for requester — was
    created by them, OR the caller holds an open approval task for it."""
    if not _scope_allows_view(scope, "view_pa"):
        return False
    if not scope["restrict"]:
        return True  # unrestricted: po_subq/agr_subq are both None together
    # Requester direct creation: PA created_by themselves is always visible to
    # them — Requester as primary or additional role (ISS-0282).
    if scope_is_requester(scope) and pa.created_by == scope["user_id"]:
        return True
    # An open task on this PA, or an approval task sent to a post the caller
    # holds (ISS-0366) → always visible (task↔visibility).
    has_task = (await db.execute(
        select(Task.id).where(
            or_(Task.assigned_user_id == scope["user_id"],
                and_(Task.type.like("approve%"), Task.assigned_user_id.is_(None),
                     Task.assigned_role.in_(scope.get("pool_roles") or [""]))),
            Task.document_type == "pa",
            Task.document_id == pa.id,
            Task.is_completed.is_(False),
        ).limit(1)
    )).scalar_one_or_none()
    if has_task is not None:
        return True

    if getattr(pa, "source", None) == "freight":
        return pa.created_by == scope["user_id"] or await sees_all_freight_pas(db, scope)

    # EPMS Direct PA: scoped off its own department (visible_direct_pa_subquery).
    if getattr(pa, "source", None) == "direct":
        if pa.created_by == scope["user_id"]:
            return True
        direct_subq = scope.get("direct_subq")
        # None here means "not built", not "unrestricted": unrestricted callers
        # returned above, and visible_direct_pa_subquery returns None exactly
        # when visible_pr_subquery does (same _RESTRICTED_ROLES test).
        if direct_subq is None:
            return False
        row = (await db.execute(
            select(PaymentApplication.id)
            .where(PaymentApplication.id == pa.id)
            .where(PaymentApplication.id.in_(direct_subq))
        )).scalar_one_or_none()
        return row is not None

    # Agreement-sourced PA: scoped off the agreement's own department/owner —
    # there is no PO/PR chain to walk. OA's Direct PAs (both po_id AND
    # agreement_id NULL) never reach here; the endpoint layer 404s those before
    # calling is_pa_visible.
    if pa.agreement_id is not None:
        row = (await db.execute(
            select(PurchaseAgreement.id)
            .where(PurchaseAgreement.id == pa.agreement_id)
            .where(PurchaseAgreement.id.in_(scope["agr_subq"]))
        )).scalar_one_or_none()
        return row is not None

    if pa.po_id is None:
        return False
    # ANY of the PA's POs being in scope makes the PA visible: a PA covering
    # three orders is one document, and someone who owns the third order is
    # entitled to see the payment that settles it. Matching only the primary PO
    # would 404 them out of a payment they are on the hook for.
    row = (await db.execute(
        select(PurchaseOrder.id)
        .where(PurchaseOrder.id.in_(po_ids_of_pa(pa.id)))
        .where(PurchaseOrder.id.in_(scope["po_subq"]))
        .limit(1)
    )).scalar_one_or_none()
    return row is not None


async def build_scope(db: AsyncSession, user: dict) -> dict:
    """Resolve access scope for a user.

    Returns a dict:
      {
        "pr_subq":  Select | None,  # scalar subquery of visible PR ids
        "po_subq":  Select | None,  # scalar subquery of visible PO ids
        "gr_po_subq": Select | None,  # PO ids whose GRs are visible
        "agr_subq": Select | None,  # scalar subquery of visible agreement ids
        "direct_subq": Select | None,  # visible EPMS Direct PA ids
        "user_id":  uuid.UUID,
        "role":     str,
        "restrict": bool,           # False = PO chain unrestricted (see all)
        "pool_roles": set[str],     # roles whose pool approval tasks are the user's
        "perms":    dict[str, bool],# union of effective permissions across active roles
      }

    `perms` includes the view_pr / view_po / view_gr / view_invoice / view_pa keys
    sourced from the Access Control Matrix (Admin Panel). Endpoints should treat
    a missing/false view_<doc> as "no list visibility" regardless of pr/po_subq.
    """
    role = user.get("role", "")
    user_id = uuid.UUID(user["sub"])
    # Resolved ONCE here and shared with visible_pr_subquery/
    # visible_agreement_subquery — each independently re-running
    # _effective_role_codes would be 3 extra queries (user_roles,
    # approval_dept_routing, supervisor check) on every PR/PO/GR/invoice/PA
    # list or detail request, not just PA ones.
    codes = await _effective_role_codes(db, role, user_id)
    # The viewer plus anyone currently delegating their approvals to them —
    # resolved ONCE and threaded into all three task-chain lookups below.
    # Deliberately NOT unioned into `codes`/_effective_role_codes: that
    # decides the unrestricted/restricted split just above, and folding a
    # delegator's roles in there would hand the delegate the delegator's
    # entire company-wide document scope, not just their open approval tasks.
    task_user_ids = {user_id} | await active_delegator_ids(db, user_id)
    # PR and GR are "all" only when an unrestricted role itself holds View PR /
    # View GR (_wide_view_keys, ISS-0155); otherwise they fall back to the
    # restricted roles' union. The PO chain (PO / Invoice / PA via po_subq) keeps
    # the any-unrestricted-role rule. Without unrestricted roles all three are
    # the same restricted subqueries as before.
    chain_wide = any(c not in _RESTRICTED_ROLES for c in codes)
    pool_roles = _own_pool_roles(codes)
    wide_views = await _wide_view_keys(db, role, codes)
    pr_wide, gr_wide = "view_pr" in wide_views, "view_gr" in wide_views
    narrow_pr = narrow_po = None
    if not (chain_wide and pr_wide and gr_wide):
        narrow_pr = await visible_pr_subquery(
            db, user, codes=codes & _RESTRICTED_ROLES, task_user_ids=task_user_ids,
            pool_roles=pool_roles)
        narrow_po = await visible_po_subquery(
            db, user, narrow_pr, task_user_ids=task_user_ids, codes=codes & _RESTRICTED_ROLES,
            pool_roles=pool_roles)
    pr_subq = None if pr_wide else narrow_pr
    po_subq = None if chain_wide else narrow_po
    gr_po_subq = None if gr_wide else narrow_po
    agr_subq = await visible_agreement_subquery(db, user, codes=codes, task_user_ids=task_user_ids)
    direct_subq = await visible_direct_pa_subquery(db, user, codes=codes, task_user_ids=task_user_ids)
    perms = await _effective_permissions(db, role, user_id)
    return {
        "pr_subq":  pr_subq,
        "po_subq":  po_subq,
        "gr_po_subq": gr_po_subq,
        "agr_subq": agr_subq,
        "direct_subq": direct_subq,
        "user_id":  user_id,
        "role":     role,
        # Requester among ANY of the user's roles (primary or additional):
        # the "own documents" rules (direct POs, uploaded invoices, own PAs)
        # follow it, like the PR rule does (ISS-0282).
        "requester": "requester" in codes,
        "restrict": po_subq is not None,
        # Roles whose role-addressed approval tasks are this user's (ISS-0366).
        "pool_roles": pool_roles,
        "perms":    perms,
    }


def scope_is_requester(scope: dict) -> bool:
    """True if the scope's user holds Requester as their primary OR an
    additional role (ISS-0282). Scopes built without the "requester" key
    (older callers, hand-made test scopes) fall back to the primary role."""
    if "requester" in scope:
        return bool(scope["requester"])
    return scope.get("role") == "requester"


def _scope_allows_view(scope: dict, view_key: str) -> bool:
    """Return True if the view_<doc> permission is granted in this scope.

    Tolerates older scopes built before the `perms` field existed (returns True).
    """
    perms = scope.get("perms")
    if perms is None:
        return True
    return bool(perms.get(view_key, False))
