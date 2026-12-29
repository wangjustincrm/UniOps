"""Unit of work (design §13.4).

One per HTTP request and one per scheduler unit (one connection, one
document, one order). Nothing is committed unless `commit()` is called;
leaving the block without it, or with an exception, rolls back.

    async with uow_factory(actor) as uow:
        ...
        await uow.commit()     # in-transaction event handlers, then COMMIT
"""
from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Sequence
from typing import Any, Protocol

from sqlalchemy import event
from sqlalchemy.ext.asyncio import AsyncSession

from uniops_base.actors import Actor
from uniops_base.audit import AuditTrail
from uniops_base.data_filter import CONTEXT, ScopeContext, context_for, set_context, sync_of
from uniops_base.authorization import PermissionChecker
from uniops_base.events import MAX_DISPATCH_ROUNDS, EventBuffer, HandlerRegistry
from uniops_base.parts import RootVersions
from uniops_base.record_events import RecordEvents


class UnitOfWork(Protocol):
    session: AsyncSession
    events: EventBuffer
    actor: Actor

    async def __aenter__(self) -> UnitOfWork: ...
    async def commit(self) -> None: ...
    async def __aexit__(self, *exc: Any) -> None: ...


# (the unit of work, its context set) -> None: reads what the installed scope policy needs for this person
Prepare = Callable[[Any], Awaitable[None]]


class SqlAlchemyUnitOfWork:
    def __init__(
        self,
        session_factory: Callable[[], AsyncSession],
        actor: Actor,
        *,
        handlers: HandlerRegistry | None = None,
        audit: AuditTrail | None = None,
        reason: str | None = None,
        permissions: PermissionChecker | None = None,
        explain: Any = None,
        prepare: Sequence[Prepare] = (),
    ) -> None:
        self._session_factory = session_factory
        self._prepare = tuple(prepare)
        self.permissions = permissions
        # (session, actor, key) -> the network zones from which a refused key would count: why it is refused
        self.explain = explain
        # Each permission asked once per unit of work (a request): the answer is the same for its life.
        self.granted: dict[str, bool] = {}
        self.actor = actor
        self.handlers = handlers or HandlerRegistry()
        self.audit = audit
        self.reason = reason
        self.events = EventBuffer()
        self.committed = False
        self.session: AsyncSession

    async def __aenter__(self) -> SqlAlchemyUnitOfWork:
        self.session = self._session_factory()
        self.session.info["actor"] = self.actor
        self.session.info["audit_reason"] = self.reason
        self.session.info[_IN_UOW] = True  # after_committed: this session's commit is awaited by its unit of work
        set_context(self.session, context_for(self.actor))  # who is asking: the data filter's scope (data_filter.py)
        try:
            for prepare in self._prepare:  # what the scope policy reads for this person, once (identity's data rules)
                await prepare(self)
        except BaseException:
            await self.session.close()
            raise
        RootVersions().attach(self.session.sync_session)  # before the audit: it sees a root its parts moved
        if self.audit is not None:
            self.audit.attach(self.session.sync_session)
        RecordEvents(self.events).attach(self.session.sync_session)  # after the audit: the same changes
        return self

    def set_reason(self, reason: str | None) -> None:
        """The reason recorded on audit rows flushed from now on."""
        self.session.info["audit_reason"] = reason

    async def commit(self) -> None:
        # Flush first: the record events (record_events.py) are raised by a flush, and a handler's writes raise more —
        # dispatch until a flush raises nothing, so COMMIT's own flush has no event left to raise.
        rounds = 0
        while True:
            await self.session.flush()
            if not len(self.events):
                break
            rounds += 1
            if rounds > MAX_DISPATCH_ROUNDS:
                raise RuntimeError(f"events still raised after {MAX_DISPATCH_ROUNDS} dispatches")
            await self.handlers.dispatch(self.events, self)
        await self.session.commit()
        self.committed = True
        await after_commit_run(self.session)

    async def rollback(self) -> None:
        self.events.drain()
        await self.session.rollback()

    async def __aexit__(self, exc_type, exc, tb) -> None:
        # close() ends an uncommitted transaction with a rollback too, but
        # keeps loaded rows readable — a read-only unit may hand them back.
        # An explicit rollback (on error) expires them, as it should.
        try:
            if exc_type is not None:
                await self.rollback()
            else:
                self.events.drain()
        finally:
            try:
                await after_commit_run(self.session)  # committed some other way (session.commit): still sent
            finally:
                await self.session.close()


class Savepoint:
    """A part of a unit of work that may be undone alone (one record of many): its writes and the events it raised go
    together — undone, both are dropped, so commit never dispatches an event whose writes were rolled back.

        sp = await Savepoint.begin(uow)   … await sp.undo()  |  await sp.keep()
        async with Savepoint.of(uow): …   # kept at the end, undone on an exception
    """

    def __init__(self, uow: Any) -> None:
        self._uow = uow
        self._tx: Any = None  # its transaction, and where its events begin: set when it starts
        self._mark = 0

    @classmethod
    def of(cls, uow: Any) -> Savepoint:
        return cls(uow)

    @classmethod
    async def begin(cls, uow: Any) -> Savepoint:
        return await cls(uow)._start()

    async def _start(self) -> Savepoint:
        self._tx, self._mark = await self._uow.session.begin_nested(), self._uow.events.mark()
        return self

    async def undo(self) -> None:
        await self._tx.rollback()
        self._uow.events.truncate(self._mark)

    async def keep(self) -> None:
        await self._tx.commit()

    async def __aenter__(self) -> Savepoint:
        return await self._start()

    async def __aexit__(self, exc_type, exc, tb) -> None:
        if exc_type is not None:
            await self.undo()
            return
        try:
            await self.keep()  # flushes: a refused write undoes it too
        except BaseException:
            await self.undo()
            raise


_ON_COMMITTED = "on_committed"  # session.info key: [(the transaction it was asked in, what to call)]


def on_committed(session: AsyncSession, fn: Callable[[], None]) -> None:
    """`fn()` once what this session did up to now is really committed: at the outermost COMMIT, and only if neither
    the savepoint it was asked in, nor one around it, nor the whole transaction was undone. (SQLAlchemy's
    `after_commit` alone does not say that: it is also sent when a savepoint is released.) The session gets one set of
    listeners, however often it asks or is used again."""
    s = session.sync_session
    if _ON_COMMITTED not in s.info:
        s.info[_ON_COMMITTED] = []
        event.listen(s, "after_commit", _committed)
        event.listen(s, "after_soft_rollback", _undone)
        event.listen(s, "after_transaction_end", _ended)
    s.info[_ON_COMMITTED].append((s.get_nested_transaction() or s.get_transaction() or s.begin(), fn))


def _committed(s: Any) -> None:
    if s.in_nested_transaction():  # a savepoint released: the outer transaction may still be undone
        return
    todo, s.info[_ON_COMMITTED] = s.info[_ON_COMMITTED], []
    for _, fn in todo:
        fn()


def _undone(s: Any, previous: Any) -> None:
    def inside(tx: Any) -> bool:
        while tx is not None and tx is not previous:
            tx = tx.parent
        return tx is not None
    s.info[_ON_COMMITTED] = [(tx, fn) for tx, fn in s.info[_ON_COMMITTED] if not inside(tx)]


_AFTER_COMMIT = "after_commit_async"  # session.info key: the awaitables whose transaction did commit, to run
_IN_UOW = "in_unit_of_work"  # session.info key: set by SqlAlchemyUnitOfWork, whose commit runs them
_log = logging.getLogger(__name__)


def after_committed(session: AsyncSession, fn: Callable[[], Awaitable[None]]) -> None:
    """`await fn()` once what this session did up to now is really committed, by `on_committed`'s rule (an undone
    savepoint or transaction drops it). The unit of work awaits it right after its COMMIT (`after_commit_run`). A
    session of no unit of work (a plain session_factory() one, a connection) is refused: nobody would await it, so it
    would be queued and never run."""
    s = getattr(session, "sync_session", None)
    if s is None or not s.info.get(_IN_UOW):
        raise TypeError("after_committed needs a unit of work's session (its commit runs it); a connection or a "
                        "plain session collects what to send and sends it after its own commit")
    on_committed(session, lambda: s.info.setdefault(_AFTER_COMMIT, []).append(fn))


async def after_commit_run(session: AsyncSession) -> None:
    """Await what `after_committed` queued and a COMMIT released, in order. A failure is logged, never raised: the work
    is committed already."""
    info = session.sync_session.info
    while todo := info.pop(_AFTER_COMMIT, []):
        for fn in todo:
            try:
                await fn()
            except Exception:
                _log.exception("after-commit step failed")


def _ended(s: Any, transaction: Any) -> None:
    if transaction.parent is None:  # over: what a commit did not call (the session closed without one) never is
        s.info[_ON_COMMITTED] = []


class UnitOfWorkFactory:
    """What the composition root hands to services and jobs: one call per unit."""

    def __init__(
        self,
        session_factory: Callable[[], AsyncSession],
        *,
        handlers: HandlerRegistry | None = None,
        audit: AuditTrail | None = None,
        permissions: PermissionChecker | None = None,
        explain: Any = None,
        prepare: Sequence[Prepare] = (),
    ) -> None:
        self.session_factory = session_factory
        self.prepare = tuple(prepare)
        self.handlers = handlers or HandlerRegistry()
        self.audit = audit
        self.permissions = permissions
        self.explain = explain

    def __call__(self, actor: Actor, *, reason: str | None = None) -> SqlAlchemyUnitOfWork:
        return SqlAlchemyUnitOfWork(
            self.session_factory, actor, handlers=self.handlers, audit=self.audit, reason=reason,
            permissions=self.permissions, explain=self.explain, prepare=self.prepare,
        )

    async def context_of(self, session: AsyncSession, actor: Actor) -> ScopeContext:
        """Another person's data scope, read as their own unit of work would read it (the same `prepare`), in this
        session: for a decision about them inside someone else's transaction (whom a notification may tell). The
        session's own context is put back; the answer is never installed."""
        ctx = context_for(actor)
        s = sync_of(session)
        mine = s.info.get(CONTEXT)
        s.info[CONTEXT] = ctx  # what `prepare` reads, for this person
        try:
            them = _AsPerson(session, actor, self.permissions)
            for prepare in self.prepare:
                await prepare(them)
        finally:
            s.info[CONTEXT] = mine
        return ctx


class _AsPerson:
    """What a `prepare` reads of a unit of work, for `context_of`: the session, the person, the permission gate."""

    def __init__(self, session: AsyncSession, actor: Actor, permissions: Any) -> None:
        self.session, self.actor, self.permissions = session, actor, permissions
