"""Built-in data hooks (CORE_DESIGN §4.2 commit algorithm, ranks 10, 20, 30) and the hook base."""

from __future__ import annotations

from typing import Any

from sqlalchemy import inspect

from platform_core.kernel import BusinessError
from platform_core.records import UowView

from .append_only import AppendOnly
from .entity import Audited, CreationAudited, HasCreationTime, SoftDelete, stamp_actor
from .markers import integrity_options

BEFORE_FLUSH = range(10, 41)
AFTER_FLUSH = range(41, 60)
BEFORE_COMMIT = range(60, 71)
AFTER_COMMIT = range(90, 100)


def phase_of(rank: int) -> str:
    if rank in BEFORE_FLUSH:
        return "before_flush"
    if rank in AFTER_FLUSH:
        return "after_flush"
    if rank in BEFORE_COMMIT:
        return "before_commit"
    if rank in AFTER_COMMIT:
        return "after_commit"
    raise ValueError(f"hook rank {rank} is outside 10-40, 41-59, 60-70, 90-99")


class HookBase:
    """No-op defaults so a hook implements only its phase."""

    name: str = ""
    rank: int = 0
    consumes: tuple[str, ...] = ()

    def before_flush(self, uow: UowView) -> None:
        pass

    def after_flush(self, uow: UowView) -> None:
        pass

    async def before_commit(self, uow: UowView) -> None:
        pass

    def after_commit(self, uow: UowView) -> None:
        pass

    def after_rollback(self, uow: UowView) -> None:
        pass


class ProvenanceHook(HookBase):
    """Rank 10: created_at (always uow.now, overriding any value set by the caller), created_by and
    created_by_kind on new rows, updated_* on modified Audited rows; one instant per UoW. The ``*_by`` id is
    stored for USER and SERVICE only, NULL for SYSTEM and ANONYMOUS (DSC §1.4); no names are stored."""

    name = "platform.provenance"
    rank = 10

    def before_flush(self, uow: UowView) -> None:
        by, kind = stamp_actor(uow.ctx.actor)
        session = uow.session
        for obj in session.new:
            if isinstance(obj, HasCreationTime):  # always the UoW's instant: evidence rows cannot be backdated
                obj.created_at = uow.now
            if isinstance(obj, CreationAudited):
                obj.created_by, obj.created_by_kind = by, kind
        for obj in session.dirty:
            if isinstance(obj, Audited) and session.is_modified(obj, include_collections=False):
                obj.updated_at = uow.now
                obj.updated_by, obj.updated_by_kind = by, kind
            if isinstance(obj, SoftDelete):
                hist = inspect(obj).attrs["deleted_at"].history
                if hist.has_changes():
                    was = hist.deleted[0] if hist.deleted else None
                    if was is None and obj.deleted_at is not None:  # soft delete: the UoW's instant, its actor
                        obj.deleted_at = uow.now
                        obj.deleted_by, obj.deleted_by_kind = by, kind
                    elif obj.deleted_at is None:  # restored
                        obj.deleted_by, obj.deleted_by_kind = None, None


def changed_columns(obj: Any) -> set[str]:
    state = inspect(obj)
    return {attr.key for attr in state.attrs if attr.history.has_changes()}


class AppendOnlyGuard(HookBase):
    """Rank 20: an AppendOnly row is never updated (outside ``mutable``) or deleted through the ORM."""

    name = "platform.append_only"
    rank = 20

    def before_flush(self, uow: UowView) -> None:
        session = uow.session
        for obj in session.deleted:
            if isinstance(obj, AppendOnly):
                raise BusinessError("record.append_only", {"table": obj.__tablename__, "op": "delete"})
        for obj in session.dirty:
            if isinstance(obj, AppendOnly):
                illegal = changed_columns(obj) - type(obj).mutable_columns()
                if illegal:
                    raise BusinessError("record.append_only", {"table": obj.__tablename__, "op": "update"})


class SoftDeleteGuard(HookBase):
    """Rank 20: a SoftDelete row is removed by setting ``deleted_at`` (``Repository.delete``), never by a DELETE."""

    name = "platform.soft_delete_guard"
    rank = 20

    def before_flush(self, uow: UowView) -> None:
        for obj in uow.session.deleted:
            if isinstance(obj, SoftDelete):
                raise BusinessError("record.hard_delete_refused", {"table": obj.__tablename__})


class PartVersionHook(HookBase):
    """Rank 30: a write to a PART bumps its Versioned root's version once per flush."""

    name = "platform.part_version"
    rank = 30

    def before_flush(self, uow: UowView) -> None:
        session = uow.session
        sync = session.sync_session
        bumped: set[tuple[type, Any]] = set()
        for obj in list(session.new) + list(session.dirty) + list(session.deleted):
            part = getattr(type(obj), "__part_of__", None)
            if part is None:
                continue
            if obj in session.dirty and not session.is_modified(obj, include_collections=False):
                continue
            root_ids = {getattr(obj, part.fk)}
            hist = inspect(obj).attrs[part.fk].history
            root_ids.update(v for v in hist.deleted or ())
            for root_id in root_ids:
                if root_id is None or (part.root, root_id) in bumped:
                    continue
                # unfiltered: a part's write always bumps its root, visible to the actor or not
                root = sync.get(part.root, root_id, execution_options=integrity_options("platform.part_version"))
                if root is None:
                    raise BusinessError("record.part_root_missing", {"table": obj.__tablename__})
                if root in session.new:
                    continue
                bumped.add((part.root, root_id))
                if "version" not in changed_columns(root):
                    root.version = root.version + 1
                if isinstance(root, Audited):  # a changed line is a change of the document
                    root.updated_at = uow.now
                    root.updated_by, root.updated_by_kind = stamp_actor(uow.ctx.actor)


def default_data_hooks() -> list[HookBase]:
    return [ProvenanceHook(), AppendOnlyGuard(), SoftDeleteGuard(), PartVersionHook()]
