"""Task inbox endpoints."""
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException
from sqlalchemy import select

from app.core.deps import CurrentUserPayload, SessionDep
from app.crud import task as task_crud
from app.models.user import User
from app.schemas.task import TaskListResponse, TaskResponse

router = APIRouter(prefix="/tasks", tags=["tasks"])


@router.get("", response_model=TaskListResponse)
async def list_tasks(
    db: SessionDep,
    user: CurrentUserPayload,
    is_completed: bool | None = None,
):
    """Return tasks for the current user (by role + personal assignment)."""
    items = await task_crud.get_for_role(
        db,
        role=user.get("role", ""),
        user_id=uuid.UUID(user["sub"]),
        is_completed=is_completed,
    )
    # Completed tab: say who closed each task (ISS-0131). One lookup for the
    # whole list; tasks the system closed have no completed_by.
    closer_ids = {t.completed_by for t in items if t.completed_by is not None}
    if closer_ids:
        names = dict((await db.execute(
            select(User.id, User.full_name).where(User.id.in_(closer_ids))
        )).all())
        for t in items:
            t.completed_by_name = names.get(t.completed_by)
    await _attach_currency(db, items)
    return {"items": items, "total": len(items)}


async def _attach_currency(db, items) -> None:
    """Give each task the currency of its document (ISS-0315).

    A task stores its document's amount but not the currency, so the Task
    Inbox and Portal Home printed every amount as CAD (a USD PA as CA$).
    One query per document type in the list. Documents of other services
    (OA claims, VMS) and tasks without an amount keep None, and the screens
    show those as before.
    """
    from app.models.agreement import PurchaseAgreement
    from app.models.invoice import Invoice
    from app.models.pa import PaymentApplication
    from app.models.po import PurchaseOrder
    from app.models.pr import PurchaseRequest
    models = {"pr": PurchaseRequest, "po": PurchaseOrder, "pa": PaymentApplication,
              "invoice": Invoice, "agr": PurchaseAgreement}
    wanted: dict[str, set] = {}
    for t in items:
        t.currency = None
        if t.amount is not None and t.document_type in models:
            wanted.setdefault(t.document_type, set()).add(t.document_id)
    found: dict = {}
    for doc_type, ids in wanted.items():
        model = models[doc_type]
        rows = (await db.execute(select(model.id, model.currency).where(model.id.in_(ids)))).all()
        found.update({(doc_type, i): c for i, c in rows})
    for t in items:
        if t.document_type in wanted:
            t.currency = found.get((t.document_type, t.document_id))


@router.post("/{task_id}/complete", response_model=TaskResponse)
async def complete_task(task_id: uuid.UUID, db: SessionDep, user: CurrentUserPayload):
    """Dismiss a NON-approval task from the inbox.

    Approval tasks are excluded on purpose. This endpoint only flips
    `is_completed`; it does not run the approval engine, so completing an
    `approve_*` task here writes no ApprovalEvent and does not advance the
    document. The document then sits in_review with zero open approve tasks, and
    because the Approve button is gated purely on holding an open approve task
    (system_admin included), it becomes unapprovable by anyone — recoverable only
    by an admin re-running routing/resync-document. That is exactly how
    PO-226-2608-01 (and 2 PRs + 2 EXPs) were stranded via the old "Mark Done"
    button, which is why the button is gone and this door is bolted.
    """
    task = await task_crud.get_by_id(db, task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="Task not found")
    if task.type.startswith("approve"):
        raise HTTPException(
            status_code=409,
            detail="Approval tasks cannot be dismissed. Approve, return or reject "
                   "the document instead — the task closes automatically.",
        )
    if task.is_completed:
        raise HTTPException(status_code=409, detail="Task already completed")
    task.is_completed = True
    task.completed_at = datetime.now(timezone.utc)
    task.completed_by = uuid.UUID(user["sub"])
    await db.flush()
    await db.refresh(task)
    return task
