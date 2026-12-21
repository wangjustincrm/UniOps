"""Record actions on one record or many (user 2026-11-23: an action is defined once, and some apply to a group of
records). The page (platform-ui/actions) defines the label, the form and where it shows; the server defines the rule
and the work, here, once per action:

    ORDER_ACTIONS = ActionRegistry(OrderRepository, [
        Action("settle", label="Mark settled", permission=SETTLE, input=SettleIn, check=settle_check, run=settle_run)])

The service's resource declares the registry (Resource.actions): the route comes from it, and /meta says each action
(its words, whether this person may use it, whether it fits many records, whether it needs a reason, what it sends).

POST /<list>/actions/<id> (`action_router`) takes the records as {id: version} (what the person saw), or "all matching"
as the list's own query string with the count the person saw (at most MAX_RECORDS). The server decides:

- the permission once (403 for the whole request; hiding in the UI is not security), and the record type's read key (a
  child's: its parents' too): what an action answers tells of its records, so the answer is the one reading gives;
- each record in a savepoint of its own: missing → failed; `check` gives a reason → skipped (the rule first, so a
  second run of a done action is skipped whatever the version, never a second write); a version that moved → failed
  ("changed since you selected it"); `run` raises a BusinessError → failed; else done;
- dry_run: the same, without `run` and without the input (the confirm step's preview: "10 will …, 2 skipped");
- the records run in the order of their ids, whatever order they were chosen in (`prepare` gets that order too), so two
  people's selections never wait for each other; the answer keeps the order asked. Locks a module takes besides can
  still do so: the database then ends one of the requests, which is answered 409, "try again", with nothing kept;
- a record's domain events go with its writes: every rollback (skipped, failed, stale, dry run) also drops the events
  it raised, so commit dispatches only those of the records done.

Each record's audit reason and log entry are its own (`run` sets them). One record and many are this one route (the
single-record endpoints went with stage 3 l); one record that was left out or failed is said as an error by the page, and
is kept on the request's audit log as one.
"""

import logging
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm.exc import StaleDataError
from starlette.datastructures import QueryParams

from uniops_base.authorization import authorize
from uniops_base.commands import Stale, check_version, require_reason
from uniops_base.errors import BusinessError, InvalidInput, NotFound
from uniops_base.field_access import check_changed, plan_of, reasons_of, snapshot
from uniops_base.query import MAX_SCOPE, QuerySpec, parse_filter, query_spec
from uniops_base.records import record_type_of
from uniops_base.uow import Savepoint
from uniops_base.routes import Router, own_commit

logger = logging.getLogger(__name__)
MAX_RECORDS = 500
DEADLOCK = "40P01"  # PostgreSQL ended this transaction: it and another waited for each other
# (uow, record) → None, or why it is skipped: the words, or the rule's own BusinessError (its words and its code)
Check = Callable[..., Awaitable["str | BusinessError | None"]]
Run = Callable[..., Awaitable[None]]                         # (uow, record, input) — or with a context: (uow, record, input, ctx)


@dataclass
class ActionContext:
    """What a run needs beside its record: the module's long-lived objects, why, and what was read before any lock."""
    runtime: Any = None
    reason: str | None = None
    prepared: Any = None
    note: str | None = None                # what to say of this record beside "done" (set by the run)
    problem: str | None = None             # done, and yet not what was asked for (a file that failed its checks): said as an error
    # How this record was asked for: by the list's query, not by name; the version the person saw (None: not said).
    by_query: bool = False
    many: bool = False
    seen: int | None = None
    leaves_sight: bool = False             # after it, the person no longer sees this record (set by the check)
    dry_run: bool = False                  # the preview: a check says why not, and refuses nothing more (workflow.py)


@dataclass(frozen=True)
class Action:
    id: str
    permission: str
    run: Run
    check: Check | None = None
    input: type[BaseModel] | None = None
    # Checks of the input alone (not of a record), e.g. a date not in the future: once, before any record (a 422).
    validate: Callable[[Any], None] | None = None
    label: str = ""
    bulk: bool = True                      # many records at once; False: one at a time (refused otherwise)
    reason: Literal["none", "optional", "required"] = "none"  # the request's own `reason`, in the record's audit
    versioned: bool = True                 # False: the record has no version (its status is the guard)
    confirm: str | None = None             # what the confirm step says
    sends: str | None = None               # what leaves the building, if anything (a file, an email)
    context: bool = False                  # run and prepare take an ActionContext
    check_context: bool = False            # the check too (a rule that needs the runtime)
    # More permissions this input needs (e.g. sending too): checked once, before any record.
    also: Callable[[Any], Sequence[str]] | None = None
    # (uow, ids, ctx) → what the runs need from outside, read before any record is locked.
    prepare: Callable[..., Awaitable[Any]] | None = None
    lock: bool = True                      # False: the record is only read (its owner is what changes, locked by the run)


BulkAction = Action  # the name it had


async def refusal(rule: Awaitable[Any]) -> BusinessError | None:
    """A service's rule (it raises what refuses) as a `check` says it: why (its words and its code), or None."""
    try:
        await rule
    except BusinessError as e:
        return e
    return None


class ActionRegistry:
    def __init__(self, repo_cls: type, actions: Sequence[Action], *, lock_first: Callable[[Any, int], Awaitable[None]] | None = None) -> None:
        """`lock_first(uow, id)`: what is locked before the record itself, where every path takes another row first (one
        order of locks, so no two of them wait for each other)."""
        self.repo_cls = repo_cls
        self.lock_first = lock_first
        self.actions = {a.id: a for a in actions}

    def __getitem__(self, action_id: str) -> Action:
        if action_id not in self.actions:
            raise NotFound("action", action_id)
        return self.actions[action_id]


class ActionIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    ids: dict[int, int | None] | None = None       # id → the version the person saw (null: the record has none)
    query: Annotated[str, Field(max_length=8000)] | None = None  # "all matching": the list's own query string
    expected: int | None = None                    # with `query`: how many the person was told match
    # With `ids`: the scope of the page they were chosen on (`field:op:value`, as ?scope=). An id it does not select is
    # refused, never acted on: a scoped page acts inside its scope only. (With `query`, the scope is in the query.)
    scope: Annotated[list[Annotated[str, Field(max_length=500)]], Field(max_length=MAX_SCOPE)] | None = None
    input: dict[str, Any] | None = None
    reason: Annotated[str, Field(max_length=2000)] | None = None  # why, where the action asks for it
    dry_run: bool = False


class ActionResult(BaseModel):
    id: int
    status: Literal["done", "skipped", "failed"]
    reason: str | None = None
    version: int | None = None
    code: str | None = None      # why it was not done, for the page's words: entity.stale, entity.not_found, the rule's own
    note: str | None = None      # what to say of a done one
    problem: str | None = None   # done, and yet not what was asked for: never said as a success
    leaves_sight: bool = False   # it takes the record out of what this person may see (a dry run says so before)


class ActionOut(BaseModel):
    action: str
    dry_run: bool
    results: list[ActionResult]
    counts: dict[str, int]


def _spec(query: str) -> QuerySpec:
    p = QueryParams(query)
    return query_spec(page=1, page_size=1, sort=p.get("sort"), search=p.get("search"), filter=p.getlist("filter") or None,
                      group=None, scope=p.getlist("scope") or None)


async def _targets(uow: Any, registry: ActionRegistry, body: ActionIn) -> dict[int, int | None]:
    if (body.ids is None) == (body.query is None):
        raise InvalidInput("action.targets", "give the records (ids) or the list's query, one of them")
    if body.ids is not None:
        if not 1 <= len(body.ids) <= MAX_RECORDS:
            raise InvalidInput("action.too_many", f"1 to {MAX_RECORDS} records at a time", {"max": MAX_RECORDS})
        if body.scope:
            outside = await registry.repo_cls(uow).outside_scope(list(body.ids), [parse_filter(s) for s in body.scope])
            if outside:
                raise BusinessError("scope.outside", f"{len(outside)} of these records are outside this page's scope: nothing was done",
                                    {"ids": outside[:20]})
        return dict(body.ids)
    repo = registry.repo_cls(uow)
    ids = await repo.matching_ids(_spec(body.query or ""), MAX_RECORDS + 1)
    if len(ids) > MAX_RECORDS:
        raise InvalidInput("action.too_many", f"more than {MAX_RECORDS} match: narrow the list first", {"max": MAX_RECORDS})
    if body.expected is not None and len(ids) != body.expected:
        raise BusinessError("action.list_changed", f"the list changed: {len(ids)} now match, not {body.expected}; look again",
                            {"now": len(ids), "expected": body.expected})
    return {i: None for i in ids}  # "all matching": as they are now


async def run_action(uow: Any, registry: ActionRegistry, action_id: str, body: ActionIn, runtime: Any = None) -> ActionOut:
    action = registry[action_id]
    await authorize(uow, action.permission)
    rt = record_type_of(registry.repo_cls.model)
    while rt is not None:
        await authorize(uow, rt.read)
        rt = rt.model.__record_registry__.get(rt.parent) if rt.parent is not None else None
    from uniops_base.auditing.scope import current_scope
    scope = current_scope()
    if scope is not None:  # ≈ AuditLogAction: the record action that runs
        scope.add_action(f"{registry.repo_cls.model.__name__}Actions", action_id)
    data = None
    if action.input is not None and not body.dry_run:
        try:
            data = action.input.model_validate(body.input or {})
        except ValidationError as e:
            raise InvalidInput("request.invalid", "the action's input is not valid",
                               {"errors": [{"field": ".".join(str(x) for x in err["loc"]), "message": err["msg"]}
                                           for err in e.errors()]}) from None
        if action.validate:
            action.validate(data)
    for key in action.also(data) if action.also and not body.dry_run else ():
        await authorize(uow, key)
    ctx = ActionContext(runtime=runtime, dry_run=body.dry_run)
    if action.reason == "required" and not body.dry_run:
        ctx.reason = require_reason(body.reason)
    elif action.reason == "optional":
        ctx.reason = (body.reason or "").strip() or None
    if not action.bulk and (body.query is not None or len(body.ids or {}) > 1):
        raise InvalidInput("action.single", "one record at a time")
    if action.versioned and body.ids is not None and None in body.ids.values():
        raise InvalidInput("entity.version_required", "send the version you edited", {"field": "ids"})
    s = uow.session
    model = registry.repo_cls.model
    out: list[ActionResult] = []
    asked = await _targets(uow, registry, body)
    targets = dict(sorted(asked.items()))
    ctx.by_query = body.query is not None
    ctx.many = len(targets) > 1
    # P1.4 §4.2: a field below editable for this person that the run changes refuses that record (field_access.denied)
    plan, reasons = plan_of(s, model), reasons_of(s, model)
    if action.prepare is not None and not body.dry_run:
        ctx.prepared = await action.prepare(uow, list(targets), ctx)
    for rid, version in targets.items():
        ctx.note = ctx.problem = None
        ctx.seen, ctx.leaves_sight = version, False
        sp = await Savepoint.begin(uow)  # a record's events go with its writes: dropped on every undo below
        try:
            if registry.lock_first is not None and action.lock:
                await registry.lock_first(uow, rid)
            record = await s.get(model, rid, with_for_update=action.lock, populate_existing=True)
            if record is None:
                raise NotFound(model.__name__, rid)
            # The rule first: what is already done (a double click, someone else) is skipped whatever its version.
            why = await action.check(uow, record, *([ctx] if action.check_context else [])) if action.check else None
            if why:
                await sp.undo()
                code, words = (why.code, why.message) if isinstance(why, BusinessError) else (None, why)
                out.append(ActionResult(id=rid, status="skipped", reason=words, code=code, version=getattr(record, "version", None)))
                continue
            if version is not None and action.versioned:
                check_version(record, version, "this record")
            if not body.dry_run:
                before = snapshot(record, plan)
                await action.run(uow, record, data, *([ctx] if action.context else []))
                check_changed(record, plan, before, reasons)
                await s.flush()
            out.append(ActionResult(id=rid, status="done", version=getattr(record, "version", None), note=ctx.note, problem=ctx.problem,
                                    leaves_sight=ctx.leaves_sight))
            if body.dry_run:
                await sp.undo()
            else:
                await sp.keep()
        except (Stale, StaleDataError) as e:
            await sp.undo()
            if isinstance(e, StaleDataError):  # found by the database, not by its version: what it says is kept
                logger.warning("stale in action %s on %s %s: %s", action_id, model.__name__, rid, e, exc_info=e)
            out.append(ActionResult(id=rid, status="failed", reason="changed since you selected it: reload and look again", code="entity.stale"))
        except BusinessError as e:
            await sp.undo()
            # A rule that refuses the request itself (workflow.py: moved meanwhile 409, outside the criteria 403): its
            # status and words when one record was asked for by id; among many, that record fails with its words.
            if getattr(e, "refuses_request", False) and not body.dry_run and body.ids is not None and len(targets) == 1:
                raise
            out.append(ActionResult(id=rid, status="failed", reason=e.message, code=e.code))
    if scope is not None and not body.dry_run and len(out) == 1 and out[0].status != "done":
        # One record refused: kept on the audit log as a refused request is (the answer itself is a result, not an error).
        scope.add_exception(f"{out[0].code or 'action.skipped'}: {out[0].reason}", code=out[0].code or "action.skipped")
    place = {rid: i for i, rid in enumerate(asked)}
    out.sort(key=lambda r: place[r.id])
    counts = {k: sum(1 for r in out if r.status == k) for k in ("done", "skipped", "failed")}
    return ActionOut(action=action_id, dry_run=body.dry_run, results=out, counts=counts)


def _no_runtime() -> None:
    return None


def action_router(registry: ActionRegistry, get_uow: Callable[..., Any], get_runtime: Callable[..., Any] | None = None) -> APIRouter:
    """POST /actions/{action_id}: include it in the list's router BEFORE its /{id}/… routes. `get_runtime`: the module's
    long-lived objects, for the actions that need them (ActionContext.runtime)."""
    router = Router()

    @router.post("/actions/{action_id}", response_model=ActionOut)
    @own_commit("a dry run keeps nothing")
    async def run(action_id: str, body: ActionIn, u: Annotated[Any, Depends(get_uow)],
                  rt: Annotated[Any, Depends(get_runtime or _no_runtime)] = None) -> ActionOut:
        try:
            out = await run_action(u, registry, action_id, body, rt)
            if not body.dry_run:
                await u.commit()
        except DBAPIError as e:
            if getattr(e.orig, "sqlstate", None) != DEADLOCK:
                raise
            logger.warning("deadlock in action %s on %s", action_id, registry.repo_cls.model.__name__)
            raise BusinessError("action.busy", "Someone else is changing some of these records right now. Nothing was "
                                "done: try again.") from e
        return out

    return router
