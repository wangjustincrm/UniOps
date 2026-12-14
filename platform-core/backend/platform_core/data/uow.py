"""UnitOfWork and its factory (CORE_DESIGN §4.2): one transaction, features attached as ranked hooks.

Commit algorithm: flush -> round loop over before_commit hooks with pending work (each round ends with a
flush) -> final flush and the "no unread consumed entries" assertion -> COMMIT -> after_commit hints.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from contextvars import ContextVar, Token
from datetime import UTC, datetime
from typing import Any, Literal

from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.sql.expression import (ReleaseSavepointClause, RollbackToSavepointClause, SavepointClause)

from platform_core.kernel import BusinessError, ExecutionContext, PlatformError
from platform_core.records import PermissionCheck, ScopePolicy, SessionHook, StatementFilter, SystemOnlyPermissions

from .append_only import append_only_class
from .data_filters import SOFT_DELETE_FILTER, DataFilterDef, DataFilterSet, FilterState
from .hooks import phase_of
from .integrity import IntegrityReads
from .items import Items
from .markers import INTEGRITY, forged, is_integrity, seen_options, was_seen
from .time_guard import check_zone_safe

_SAVEPOINT_SQL = (SavepointClause, RollbackToSavepointClause, ReleaseSavepointClause)


def _current_task() -> asyncio.Task[Any] | None:
    try:
        return asyncio.current_task()
    except RuntimeError:
        return None

log = logging.getLogger("platform.uow")

# The open owner UoW (never a bare session). It is used only to make a nested factory call join or raise, and
# only from the task that opened it: a child task (gather/create_task copy the context) cannot join, it opens
# its own UoW. spawn() runs in a fresh Context, so a background task never sees it at all.
_open_uow: ContextVar["UnitOfWork | None"] = ContextVar("platform_open_uow", default=None)


class UnitOfWorkFactory:
    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession], hooks: Sequence[SessionHook] = (), *,
                 statement_filters: Sequence[StatementFilter] = (), max_rounds: int = 10,
                 max_events: int = 10_000, time_guard: bool = True, data_filters: Sequence[DataFilterDef] = (),
                 scope_policy: ScopePolicy | None = None, permissions: PermissionCheck | None = None):
        """Every unit of work runs the data filters (soft delete first, then ``data_filters``). With a
        ``scope_policy``, the scope filter and the write guard narrow and check Scoped rows; without one they
        refuse every Scoped table (data/scope.py)."""
        from .scope import ScopeFilter, ScopeWriteBackstop, ScopeWriteGuard
        for d in data_filters:
            if d.name.startswith("platform."):
                raise PlatformError("filter.name_reserved", {"name": d.name})
        self.data_filters = DataFilterSet([SOFT_DELETE_FILTER, *data_filters])
        self.scope_policy = scope_policy
        self.permissions: PermissionCheck = permissions or SystemOnlyPermissions()
        builtin: list[StatementFilter] = [self.data_filters, ScopeFilter()]
        hooks = [*hooks, ScopeWriteGuard(), ScopeWriteBackstop()]
        names: set[str] = set()
        by_phase: dict[str, list[SessionHook]] = {p: [] for p in ("before_flush", "after_flush", "before_commit",
                                                                  "after_commit")}
        for hook in hooks:
            if not hook.name or hook.name in names:
                raise ValueError(f"hook name missing or duplicate: {hook.name!r}")
            names.add(hook.name)
            phase = phase_of(hook.rank)
            if phase == "before_commit" and not tuple(getattr(hook, "consumes", ())):
                raise ValueError(f"before_commit hook {hook.name} must declare the lists it consumes")
            by_phase[phase].append(hook)
        for lst in by_phase.values():
            lst.sort(key=lambda h: (h.rank, h.name))
        self.sessionmaker = sessionmaker
        self.hooks: tuple[SessionHook, ...] = tuple(sorted(hooks, key=lambda h: (h.rank, h.name)))
        self.phases = {k: tuple(v) for k, v in by_phase.items()}
        self.consumers = tuple(h for h in self.hooks if tuple(getattr(h, "consumes", ())))
        filter_names = [f.name for f in (*builtin, *statement_filters)]
        if len(set(filter_names)) != len(filter_names):
            raise PlatformError("filter.duplicate", {"names": ",".join(sorted(filter_names))})
        self.statement_filters = (*builtin, *statement_filters)
        # what disable() may suspend: every data filter by name, and the scope filter when attached
        self.filter_names = (*self.data_filters.names, *(("platform.scope",) if scope_policy is not None else ()))
        self.max_rounds = max_rounds
        self.max_events = max_events
        self.time_guard = time_guard

    def __call__(self, ctx: ExecutionContext, *,
                 join: Literal["require_new", "join", "other_module"] = "require_new") -> "UnitOfWork":
        """Inside an open unit of work a plain call is refused (``uow.nested``). ``join`` shares the open one of
        THIS factory; ``other_module`` opens this module's own beside the caller's (D0-4), never a second one of a
        module that is already in the chain."""
        outer = _open_uow.get()
        if outer is not None and outer.is_open:
            if _current_task() is not outer._owner_task:
                if join == "join":
                    raise PlatformError("uow.foreign_task")
                return UnitOfWork(self, ctx)  # a child task opens its own unit of work
            if join == "join" and outer.factory is self:
                return JoinedUnitOfWork(outer)  # type: ignore[return-value]
            if join == "other_module" and not outer.in_chain(self):
                return UnitOfWork(self, ctx)
            raise PlatformError("uow.nested")
        return UnitOfWork(self, ctx)


class UnitOfWork:
    def __init__(self, factory: UnitOfWorkFactory, ctx: ExecutionContext):
        now = ctx.clock.now()
        if now.tzinfo is None:
            raise PlatformError("uow.naive_clock")
        self.factory = factory
        self.ctx = ctx
        self.now: datetime = now.astimezone(UTC)  # read once per UoW
        self.items = Items()
        self.filter_state = FilterState(factory.filter_names)
        self._cursors: dict[tuple[str, str], int] = {}
        self.session: AsyncSession = None  # type: ignore[assignment]
        self.state: Literal["new", "open", "committed", "rolled_back", "closed"] = "new"
        self.poisoned = False
        self._savepoint_depth = 0
        self._quiet_rollback = False
        self._commit_allowed = False  # set only by commit() and a savepoint release
        self._opening_savepoint = False  # set only by savepoint()
        self._owner_task: asyncio.Task[Any] | None = None
        self._token: Token[UnitOfWork | None] | None = None
        self._outer: UnitOfWork | None = None  # the caller's, when opened with join="other_module"

    @property
    def filters(self) -> frozenset[str]:
        """The attached filters that are on now (suspended ones left out)."""
        return self.filter_state.active()

    @property
    def permissions(self) -> PermissionCheck:
        return self.factory.permissions

        # ── lifecycle (owner only) ────────────────────────────────────────────────────────────────────
    @property
    def is_owner(self) -> bool:
        return True

    @property
    def is_open(self) -> bool:
        return self.state == "open"

    def in_chain(self, factory: UnitOfWorkFactory) -> bool:
        uow: UnitOfWork | None = self
        while uow is not None:
            if uow.factory is factory:
                return True
            uow = uow._outer
        return False

    async def __aenter__(self) -> "UnitOfWork":
        if self.state != "new":
            raise PlatformError("uow.reentered")
        self.session = self.factory.sessionmaker()
        sync = self.session.sync_session
        sync.info["platform_uow"] = self
        event.listen(sync, "before_flush", self._on_before_flush)
        event.listen(sync, "after_flush", self._on_after_flush)
        event.listen(sync, "do_orm_execute", self._on_execute)
        event.listen(sync, "after_soft_rollback", self._on_soft_rollback)
        event.listen(sync, "before_commit", self._on_before_commit)
        event.listen(sync, "after_begin", self._on_after_begin)
        original_begin_nested = sync.begin_nested

        def begin_nested() -> Any:  # only uow.savepoint() may open a SAVEPOINT
            if not self._opening_savepoint:
                raise PlatformError("uow.savepoint_outside")
            return original_begin_nested()

        sync.begin_nested = begin_nested  # type: ignore[method-assign]
        self._owner_task = _current_task()
        outer = _open_uow.get()
        self._outer = outer if outer is not None and outer.is_open and outer._owner_task is self._owner_task else None
        self._token = _open_uow.set(self)
        self.state = "open"
        return self

    async def __aexit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        try:
            if self.state == "open":  # never committed: roll back (an owner commits explicitly)
                await self._rollback()
        finally:
            self._quiet_rollback = True
            try:
                await self.session.close()
            finally:
                if self._token is not None:
                    _open_uow.reset(self._token)
                self.state = "closed"

    def _usable(self) -> None:
        if self.state != "open":
            raise PlatformError("uow.closed", {"state": self.state})
        if self.poisoned:
            raise PlatformError("uow.poisoned")

    def _flush_failed(self) -> None:
        if self._savepoint_depth == 0:
            self.poisoned = True

    # ── items ────────────────────────────────────────────────────────────────────────────────────
    def unread(self, key: str, hook: SessionHook) -> list[Any]:
        lst = self.items.get(key, [])
        cursor = self._cursors.get((hook.name, key), 0)
        self._cursors[(hook.name, key)] = len(lst)
        return list(lst[cursor:])

    def _pending(self, hook: SessionHook) -> bool:
        return any(len(self.items.get(k, ())) > self._cursors.get((hook.name, k), 0) for k in hook.consumes)

    # ── session events ───────────────────────────────────────────────────────────────────────────
    def _on_before_flush(self, session: Any, flush_context: Any, instances: Any) -> None:
        if self.poisoned:
            raise PlatformError("uow.poisoned")
        try:
            for hook in self.factory.phases["before_flush"]:
                hook.before_flush(self)
        except BaseException:
            self._flush_failed()
            raise

    def _on_after_flush(self, session: Any, flush_context: Any) -> None:
        try:
            for hook in self.factory.phases["after_flush"]:
                hook.after_flush(self)
            if len(self.items.get("events", ())) > self.factory.max_events:
                raise BusinessError("uow.too_many_events", {"max": self.factory.max_events})
        except BaseException:
            self._flush_failed()
            raise

    def _on_soft_rollback(self, session: Any, previous_transaction: Any) -> None:
        # a rollback we did not ask for is a failed flush; inside a savepoint the savepoint contains it
        if not self._quiet_rollback and self._savepoint_depth == 0:
            self.poisoned = True

    def _on_before_commit(self, session: Any) -> None:
        if not self._commit_allowed:  # session.commit() by anyone but UnitOfWork.commit / savepoint release
            raise PlatformError("uow.not_owner")

    def _on_after_begin(self, session: Any, transaction: Any, connection: Any) -> None:
        if not event.contains(connection, "before_execute", self._guard_connection):
            event.listen(connection, "before_execute", self._guard_connection)
            event.listen(connection, "before_cursor_execute", self._guard_driver_sql)

    def _guard_driver_sql(self, conn: Any, cursor: Any, statement: Any, parameters: Any, context: Any,
                          executemany: bool) -> None:
        """exec_driver_sql() skips before_execute: a statement not compiled from a construct is refused."""
        if getattr(context, "compiled", None) is None and not self.session.sync_session._flushing:
            raise PlatformError("data.raw_connection_refused")

    def _guard_connection(self, conn: Any, clauseelement: Any, multiparams: Any, params: Any,
                          execution_options: Any) -> None:
        """Every statement on the UoW's connection must have passed _on_execute, except the flush's own DML and
        SAVEPOINT bookkeeping. `await session.connection()` then `conn.execute(...)` is refused."""
        if self.session.sync_session._flushing or isinstance(clauseelement, _SAVEPOINT_SQL):
            return
        if was_seen(execution_options):
            return
        raise PlatformError("data.raw_connection_refused")

    def _on_execute(self, state: Any) -> None:
        if self.poisoned:
            raise PlatformError("uow.poisoned")
        stmt = state.statement
        options = state.execution_options
        bad = forged(options)
        if bad is not None:
            raise PlatformError("data.integrity_forged" if bad == INTEGRITY else "data.unscoped_forged")
        if self.factory.time_guard:
            check_zone_safe(stmt)
        if getattr(stmt, "is_dml", False) and (getattr(stmt, "is_update", False) or getattr(stmt, "is_delete", False)):
            _refuse_append_only_dml(stmt)
        if not is_integrity(options):
            for flt in self.factory.statement_filters:
                stmt = flt.apply(stmt, self, options)
        if stmt is not state.statement:
            state.statement = stmt
        state.update_execution_options(**seen_options())

    # ── operations ───────────────────────────────────────────────────────────────────────────────
    async def flush(self) -> None:
        self._usable()
        try:
            await self.session.flush()
        except BaseException:
            self._flush_failed()
            raise

    async def commit(self) -> None:
        self._usable()
        if self._savepoint_depth:
            raise PlatformError("uow.commit_in_savepoint")
        try:
            await self.flush()
            rounds = 0  # at most max_rounds rounds of before_commit work
            while any(self._pending(h) for h in self.factory.phases["before_commit"]):
                if rounds >= self.factory.max_rounds:
                    raise PlatformError("uow.event_loop")
                for hook in self.factory.phases["before_commit"]:
                    if self._pending(hook):
                        await hook.before_commit(self)
                await self.flush()
                rounds += 1
            await self.flush()
            if any(self._pending(h) for h in self.factory.consumers):
                raise PlatformError("uow.event_loop")
            self._commit_allowed = True
            try:
                await self.session.commit()
            finally:
                self._commit_allowed = False
        except BaseException:
            if self.state == "open":
                await self._rollback()
            raise
        self.state = "committed"
        for hook in self.factory.phases["after_commit"]:
            try:
                hook.after_commit(self)
            except Exception:  # in-process hints only; never fail a committed UoW
                log.exception("after_commit hook %s failed", hook.name)

    async def rollback(self) -> None:
        if self.state != "open":
            raise PlatformError("uow.closed", {"state": self.state})
        await self._rollback()

    async def _rollback(self) -> None:
        self._quiet_rollback = True
        try:
            await self.session.rollback()
        finally:
            self._quiet_rollback = False
            self.state = "rolled_back"
        for hook in self.factory.hooks:
            try:
                hook.after_rollback(self)
            except Exception:
                log.exception("after_rollback hook %s failed", hook.name)

    @asynccontextmanager
    async def savepoint(self) -> AsyncIterator[None]:
        """Marks every items list and read cursor; a rollback truncates both."""
        self._usable()
        marks = self.items.marks()
        cursors = dict(self._cursors)
        self._opening_savepoint = True
        try:
            nested = await self.session.begin_nested()
        finally:
            self._opening_savepoint = False
        self._savepoint_depth += 1
        try:
            yield
            await self.session.flush()
        except BaseException:
            try:
                # also when a failed flush already deactivated it: the rollback restores the outer transaction
                self._quiet_rollback = True
                try:
                    await nested.rollback()
                finally:
                    self._quiet_rollback = False
            finally:
                self._savepoint_depth -= 1
                self.items.truncate_to(marks)
                self._cursors = cursors
            raise
        else:
            self._savepoint_depth -= 1
            self._commit_allowed = True  # RELEASE SAVEPOINT fires the session's before_commit too
            try:
                await nested.commit()
            except BaseException:
                self._flush_failed()
                raise
            finally:
                self._commit_allowed = False

    def integrity(self, reason: str) -> IntegrityReads:
        """Unfiltered checks that never return rows: exists, count, DML execute."""
        self._usable()
        return IntegrityReads(self, reason)


class JoinedUnitOfWork:
    """What a nested ``join="join"`` call gets: the outer UoW, without the right to commit or roll back."""

    def __init__(self, outer: UnitOfWork):
        object.__setattr__(self, "_outer", outer)

    @property
    def is_owner(self) -> bool:
        return False

    def __getattr__(self, name: str) -> Any:
        return getattr(self._outer, name)

    async def __aenter__(self) -> "JoinedUnitOfWork":
        return self

    async def __aexit__(self, *exc: Any) -> None:
        return None

    async def commit(self) -> None:
        raise PlatformError("uow.not_owner")

    async def rollback(self) -> None:
        raise PlatformError("uow.not_owner")


async def commit_shielded(uow: UnitOfWork) -> None:
    """Commit so that cancelling the caller cannot stop the commit half way; it commits exactly once.

    The commit runs to completion; a cancellation that arrived meanwhile is re-raised afterwards. The
    inner task is awaited before returning, so the session is never used by two tasks at once.
    """
    task = asyncio.ensure_future(uow.commit())
    cancelled = False
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            if task.done() and task.cancelled():
                raise
            cancelled = True
        except BaseException:  # the commit failed; decided below together with any cancellation
            pass
    if cancelled:  # the cancellation wins; a commit failure travels as its cause, never swallowing it
        failure = None if task.cancelled() else task.exception()
        if failure is not None:
            log.warning("commit failed while the caller was cancelled: %s", type(failure).__name__)
            raise asyncio.CancelledError() from failure
        raise asyncio.CancelledError()
    task.result()  # re-raise a commit failure


def _dml_columns(stmt: Any) -> set[str]:
    keys: list[Any] = []
    for attr in ("_values", "_ordered_values"):
        val = getattr(stmt, attr, None)
        if isinstance(val, dict):
            keys.extend(val)
        elif val:
            keys.extend(k for k, _ in val)
    for row in getattr(stmt, "_multi_values", ()) or ():
        for item in row:
            if isinstance(item, dict):
                keys.extend(item)
    return {str(getattr(k, "key", None) or getattr(k, "name", None) or k) for k in keys}


def _refuse_append_only_dml(stmt: Any) -> None:
    """Bulk UPDATE/DELETE through the session on an AppendOnly table: DELETE never; UPDATE only of the
    declared ``mutable`` columns (the DB trigger covers the evidence tables beyond this)."""
    table = getattr(stmt, "table", None)
    cls = append_only_class(getattr(table, "name", None))
    if cls is None:
        return
    if stmt.is_delete:
        raise BusinessError("record.append_only", {"table": table.name, "op": "bulk_delete"})
    columns = _dml_columns(stmt)
    if not columns or columns - cls.mutable_columns():
        raise BusinessError("record.append_only", {"table": table.name, "op": "bulk_update"})
