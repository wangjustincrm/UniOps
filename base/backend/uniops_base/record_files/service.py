"""A person's files on a record (docs/design/record-files.md §5, §6, §12): declared once on the record's service,

    resource = Resource(path="/contacts", ..., attachments=RecordFiles(model=ContactFile))

and served by `resource_router` under `{path}/{id}/files`. No key of its own (Q1): reading the files is reading the
record (record_access.py: its read key, the row visible, else 403 / 404); changing them is changing the record (its
write key, and the row inside the person's Edit data rule, else `record_file.not_allowed` in the allowed engine's
words). A module may add a stricter key for the bytes (`download_permission`) or the changes (`write_permission`).
Field access: the record type may declare the pseudo-field `files` (`AccessField("Files", pseudo=True)`): hidden →
403 everywhere and no tab; read_only → list and download, no change; masked → names only, no download.

An upload is checked before anything is kept: the body is bounded while it arrives (`counted`, §12.2), the bytes'
type is found from the bytes (types.py), the name cleaned, the same bytes on the same record refused, and the record's
caps checked after `SELECT … FOR UPDATE` on the record's own row in the same transaction (§12.4). A removed file keeps
its bytes but is never listed and never downloaded, by anyone, in v1 (§12.5): only the record's History says it."""
from __future__ import annotations

import hashlib
import os
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import String, cast, func, select

from uniops_base import security
from uniops_base.authorization import authorize, may, note_action
from uniops_base.clock import clock
from uniops_base.correlation import current as current_correlation
from uniops_base.data_filter import action_blocks, row_reason, spec_for
from uniops_base.errors import BusinessError, InvalidInput, NotFound
from uniops_base.field_access import access_fields_of, denied, level, reason_for
from uniops_base.record_access import RECORD_ACCESS, RecordAccess
from uniops_base.record_files.models import NOTE_MAX, REASON_MAX, RecordFileMixin
from uniops_base.record_files.types import DEFAULT_TYPES, TYPES, Refused, clean_name, detect
from uniops_base.records import record_type_of
from uniops_base.request_log import current_route
from uniops_base.sentences import one_line

FIELD = "files"                       # the field-access pseudo-field
DEFAULT_MAX_BYTES = 20 * 1024 * 1024  # per file
DEFAULT_MAX_RECORD_BYTES = 200 * 1024 * 1024
DEFAULT_MAX_COUNT = 100
FORM_ALLOWANCE = 64 * 1024            # the multipart form's own bytes beside the file
NOTE_PART_MAX = 2048                  # a text part of the form (the note, the reason)

# A virus scanner (Q9): (bytes, name) → None when clean, else the words of the refusal. None: no scanner is set, and
# Health says so (uploaded files are not scanned).
Scanner = Callable[[bytes, str], Awaitable[str | None]]
_scanner: Scanner | None = None


def use_scanner(scanner: Scanner | None) -> None:
    global _scanner
    _scanner = scanner


def scanner() -> Scanner | None:
    return _scanner


def size_words(n: int) -> str:
    if n >= 1024 * 1024:
        return f"{n / (1024 * 1024):.1f} MB".replace(".0 MB", " MB")
    if n >= 1024:
        return f"{round(n / 1024)} KB"
    return f"{n} bytes"


def _setting(environ: Mapping[str, str], name: str, default: int) -> int:
    raw = (environ.get(name) or "").strip()
    return int(raw) if raw.isdigit() and int(raw) > 0 else default


@dataclass(frozen=True)
class Caps:
    file: int
    record: int
    count: int

    @property
    def body(self) -> int:
        """What one upload request may send at most: the file and the form's own allowance."""
        return self.file + FORM_ALLOWANCE


@dataclass(frozen=True)
class RecordFiles:
    """The record takes a person's files. The caps left None are the server's (`<PREFIX>_RECORD_FILES_MAX_BYTES`,
    `_MAX_PER_RECORD_BYTES`, `_MAX_COUNT`, read when used); a value given lowers them for this record type, never
    raises them. `types` narrows the base's table (types.py), never widens it."""
    model: type
    max_bytes: int | None = None
    max_record_bytes: int | None = None
    max_count: int | None = None
    types: tuple[str, ...] = DEFAULT_TYPES
    download_permission: str | None = None
    write_permission: str | None = None
    prefix: str = "APP"
    environ: Mapping[str, str] | None = field(default=None, compare=False)

    def __post_init__(self) -> None:
        if not (isinstance(self.model, type) and issubclass(self.model, RecordFileMixin)):
            raise TypeError(f"RecordFiles: {self.model!r} is not a RecordFileMixin model")
        unknown = [t for t in self.types if t not in TYPES]
        if unknown or not self.types:
            raise TypeError(f"RecordFiles: types {unknown or '()'} are not in the base's table")

    def caps(self) -> Caps:
        env = os.environ if self.environ is None else self.environ
        p = f"{self.prefix}_RECORD_FILES"

        def one(own: int | None, name: str, default: int) -> int:
            server = _setting(env, f"{p}_{name}", default)
            return server if own is None else min(own, server)
        return Caps(one(self.max_bytes, "MAX_BYTES", DEFAULT_MAX_BYTES),
                    one(self.max_record_bytes, "MAX_PER_RECORD_BYTES", DEFAULT_MAX_RECORD_BYTES),
                    one(self.max_count, "MAX_COUNT", DEFAULT_MAX_COUNT))

    def type_list(self) -> list[dict[str, Any]]:
        return [{"label": TYPES[k].label, "extensions": list(TYPES[k].extensions)} for k in self.types]


def too_large(cap: int, name: str | None = None, size: int | None = None) -> BusinessError:
    what = f"{name} is {size_words(size)}" if name and size is not None and size <= cap else \
        f"{name or 'The file'} is over {size_words(cap)}"
    return BusinessError("record_file.too_large", f"{what}; a file may be at most {size_words(cap)}.",
                         {"max_bytes": cap}, status_code=413)


def counted(receive: Callable[[], Awaitable[dict]], bound: int, cap: int) -> Callable[[], Awaitable[dict]]:
    """The request's body as it arrives, with or without a Content-Length (§12.2): past `bound` bytes it stops with
    413 before the chunk that crosses it reaches the form parser, so its temporary spool never holds more."""
    seen = 0

    async def wrapped() -> dict:
        nonlocal seen
        message = await receive()
        if message.get("type") == "http.request":
            seen += len(message.get("body", b""))
            if seen > bound:
                raise too_large(cap)
        return message
    return wrapped


def _hidden_files() -> BusinessError:
    return BusinessError("field_access.denied", "You may not see this record's files.",
                         {"field": FIELD, "level": "denied", "reason": "You may not see this record's files."},
                         status_code=403)


class FilesOf:
    """The files of one record type, for one request: the owning list service's unit of work, keys and field plan."""

    def __init__(self, service: Any, decl: RecordFiles) -> None:
        self.svc, self.decl, self.uow = service, decl, service.uow
        self.parent = service.repo_cls.model
        self.rt = record_type_of(self.parent)
        self.record_type = self.rt.key if self.rt is not None else self.parent.__tablename__
        self.m = decl.model

    # ── who may ──────────────────────────────────────────────────────────────
    def _access(self) -> RecordAccess:
        registry = self.parent.__record_registry__
        return RECORD_ACCESS if registry is RECORD_ACCESS.types else RecordAccess(registry, visible=RECORD_ACCESS.visible)

    def level(self) -> str:
        if FIELD not in access_fields_of(self.parent):
            return "editable"
        return level(self.svc.field_plan(), FIELD)

    async def _read(self, id: int) -> None:
        if self.rt is not None:
            await self._access().may_read(self.uow, self.rt.key, id, by_pk=True)
        else:
            await authorize(self.uow, self.svc.read_permission)
            await self.svc.repo.get(id)
        if self.level() == "hidden":
            raise _hidden_files()

    def _write_keys(self) -> list[str]:
        keys = [k for k in (getattr(self.svc, "write_permission", None), self.decl.write_permission) if k]
        if not keys:
            raise TypeError(f"{type(self.svc).__name__}: record files need a write key (a CrudService)")
        return keys

    async def check_write(self, id: int, *, lock: bool = False) -> Any:
        """The record may take a change of its files now, else refused: its keys (403), visible (404), then the row
        inside the Edit data rule and the files field editable (`record_file.not_allowed` / `field_access.denied`).
        `lock`: the record's row is locked FOR UPDATE first (the caps are checked under it)."""
        for k in self._write_keys():
            await authorize(self.uow, k)
        await self._read(id)
        entity = await self.svc.repo.get(id, for_update=lock)
        if (why := self._row_refusal(entity)) is not None:
            raise BusinessError("record_file.not_allowed", why, {"record_type": self.record_type, "id": id},
                                status_code=403)
        lv = self.level()
        if lv != "editable":
            raise denied(self.rt, FIELD, lv, self.svc.field_reasons())
        return entity

    def _row_refusal(self, entity: Any) -> str | None:
        """The allowed engine's words for a row outside the person's Edit cell (services.CrudService.allowed)."""
        rt = self.rt
        if rt is None:
            return None
        spec = spec_for(self.uow.session, self.parent, "write") if rt.parent is None else None
        if spec is None or spec.admits(entity):
            return None
        blocks = action_blocks(self.uow.session, self.parent, "write")
        return row_reason(rt, "write", blocks) if blocks else f"You may see this {rt.label.lower()} but not change it."

    async def allowed(self, entity: Any, write: dict[str, Any]) -> dict[str, Any]:
        """For /{id}/allowed: whether this person may change the record's files now, and why not."""
        if not write.get("allowed"):
            return {"allowed": False, "code": write.get("code"), "reason": write.get("reason")}
        if self.decl.write_permission and not await may(self.uow, self.decl.write_permission):
            return {"allowed": False, "code": "auth.forbidden", "reason": "Your role does not let you change its files."}
        lv = self.level()
        if lv != "editable":
            return {"allowed": False, "code": "field_access.denied",
                    "reason": reason_for(self.rt, FIELD, lv, self.svc.field_reasons())
                    or "You may not see this record's files."}
        return {"allowed": True, "code": None, "reason": None}

    async def meta(self) -> dict[str, Any] | None:
        """/meta capabilities.attachments: None when the files are hidden from this person (no tab)."""
        lv = self.level()
        if lv == "hidden":
            return None
        keys = [k for k in (getattr(self.svc, "write_permission", None), self.decl.write_permission) if k]
        writes = bool(keys) and all([await may(self.uow, k) for k in keys]) and lv == "editable"
        downloads = lv != "masked" and (self.decl.download_permission is None
                                        or await may(self.uow, self.decl.download_permission))
        c = self.decl.caps()
        return {"allowed": writes, "download": downloads, "max_bytes": c.file, "max_record_bytes": c.record,
                "max_count": c.count, "types": self.decl.type_list()}

    # ── reads ────────────────────────────────────────────────────────────────
    def _of(self, id: int) -> Any:
        m = self.m
        return (m.record_type == self.record_type) & (m.record_key == str(id))

    async def list(self, id: int) -> list[dict[str, Any]]:
        await self._read(id)
        m = self.m
        rows = (await self.uow.session.execute(
            select(m).where(self._of(id), m.removed_at.is_(None)).order_by(m.created_at.desc(), m.id.desc())
        )).scalars().all()
        return [self.row(r) for r in rows]

    @staticmethod
    def row(r: Any) -> dict[str, Any]:
        return {"id": r.id, "name": r.name, "note": r.note, "size": r.size, "media_type": r.media_type,
                "created_at": r.created_at.isoformat() if r.created_at else None, "created_by_name": r.created_by_name}

    async def _active(self, id: int, fid: int, *, lock: bool = False) -> Any:
        m = self.m
        stmt = select(m).where(m.id == fid, self._of(id), m.removed_at.is_(None))
        row = (await self.uow.session.execute(stmt.with_for_update() if lock else stmt)).scalar_one_or_none()
        if row is None:
            raise NotFound("File", fid)
        return row

    async def content(self, id: int, fid: int) -> tuple[str, bytes]:
        """The bytes, for a download (always an attachment) — each one an audit-log action: who, which record,
        which file. A removed file is 404 for everyone (§12.5)."""
        await self._read(id)
        if self.level() == "masked":
            raise BusinessError("field_access.denied", "You see this record's files by name only: you may not open them.",
                                {"field": FIELD, "level": "masked",
                                 "reason": "You see this record's files by name only."}, status_code=403)
        if self.decl.download_permission:
            await authorize(self.uow, self.decl.download_permission)
        row = await self._active(id, fid)
        data = await self.uow.session.scalar(select(self.m.content).where(self.m.id == row.id))  # deferred: asked for
        note_action(type(self.svc).__name__, "file_download")
        from uniops_base.auditing.scope import current_scope
        if (scope := current_scope()) is not None:
            scope.log.extra["record_file"] = {"record_type": self.record_type, "id": id, "file_id": row.id,
                                              "name": row.name, "size": row.size}
        return row.name, data

    # ── writes ───────────────────────────────────────────────────────────────
    async def _found(self, id: int, upload: Any) -> tuple[str, Any, bytes, str]:
        """The file's bytes, bounded; its type from the bytes; its cleaned name; its sha256 — or the refusal."""
        caps = self.decl.caps()
        data = await upload.read(caps.file + 1)
        raw = getattr(upload, "filename", None)
        shown = clean_name(raw)
        if len(data) > caps.file:
            raise too_large(caps.file, shown)
        try:
            t = detect(data, shown, self.decl.types)
        except Refused as e:
            if e.logged:
                await self._log_refused(id, shown, e)
            raise BusinessError(e.code, e.words, {"name": shown}, status_code=422) from None
        if (s := scanner()) is not None and (verdict := await s(data, shown)) is not None:
            raise BusinessError("record_file.scan_refused", verdict, {"name": shown}, status_code=422)
        return clean_name(raw, t.extensions[0]), t, data, hashlib.sha256(data).hexdigest()

    async def _log_refused(self, id: int, name: str, e: Refused) -> None:
        a = self.uow.actor
        ip = getattr(getattr(a, "network", None), "ip", None)
        await security.record(security.SecurityEvent(
            action="record_file_refused", user_id=str(a.user_id) if a.user_id else None, user_name=a.name, role=a.role,
            route=current_route(), correlation_id=current_correlation(), client_ip=str(ip) if ip is not None else None,
            detail={"record_type": self.record_type, "id": id, "name": name, "found": e.found, "code": e.code,
                    **security.login_as(a)}))

    async def _fits(self, id: int, size: int, sha: str, *, leaving: Any = None) -> None:
        """The same bytes not already on the record, and the record's caps (the record's row is locked)."""
        m = self.m
        same = (await self.uow.session.execute(select(m).where(self._of(id), m.removed_at.is_(None), m.sha256 == sha)
                                               )).scalars().first()
        if same is not None and same is not leaving:
            raise BusinessError("record_file.already", f"This file is already on this record, as {same.name}.",
                                {"file_id": same.id}, status_code=409)
        where = [self._of(id), m.removed_at.is_(None)] + ([m.id != leaving.id] if leaving is not None else [])
        count, total = (await self.uow.session.execute(
            select(func.count(), func.coalesce(func.sum(m.size), 0)).where(*where))).one()
        caps = self.decl.caps()
        if count + 1 > caps.count:
            raise BusinessError("record_file.record_full", f"This record already holds {count} files; at most "
                                f"{caps.count}. Remove a file first.", {"max_count": caps.count}, status_code=422)
        if total + size > caps.record:
            raise BusinessError("record_file.record_full", f"This record already holds {size_words(int(total))} in "
                                f"{count} {'file' if count == 1 else 'files'}; at most {size_words(caps.record)}. "
                                "Remove a file first.", {"max_record_bytes": caps.record}, status_code=422)

    def _new(self, id: int, name: str, t: Any, data: bytes, sha: str, note: str | None) -> Any:
        return self.m(record_type=self.record_type, record_key=str(id), name=name, note=_note(note), size=len(data),
                      sha256=sha, media_type=t.media_type, content=data)

    async def upload(self, id: int, upload: Any, note: str | None) -> dict[str, Any]:
        await self.check_write(id, lock=True)
        name, t, data, sha = await self._found(id, upload)
        await self._fits(id, len(data), sha)
        self.uow.set_reason(f"file attached: {name} ({size_words(len(data))})")
        row = self._new(id, name, t, data, sha, note)
        self.uow.session.add(row)
        await self.uow.session.flush()
        return self.row(row)

    async def replace(self, id: int, fid: int, upload: Any, note: str | None, reason: str | None) -> dict[str, Any]:
        """The new file uploaded and the old one removed "replaced by #n", in one unit (Q4)."""
        await self.check_write(id, lock=True)
        why = _reason(reason)
        old = await self._active(id, fid, lock=True)
        name, t, data, sha = await self._found(id, upload)
        await self._fits(id, len(data), sha, leaving=old)
        if sha == old.sha256:
            raise BusinessError("record_file.already", f"This file is already on this record, as {old.name}.",
                                {"file_id": old.id}, status_code=409)
        self.uow.set_reason(f"file replaced: {old.name} by {name} ({size_words(len(data))}) — {why}")
        row = self._new(id, name, t, data, sha, note if note is not None else old.note)
        self._remove(old, f"replaced by {name} — {why}")
        await self.uow.session.flush()  # the old row is out of the unique index before the new one goes in
        self.uow.session.add(row)
        await self.uow.session.flush()
        old.replaced_by_id = row.id
        await self.uow.session.flush()
        return self.row(row)

    async def remove(self, id: int, fid: int, reason: str | None) -> dict[str, Any]:
        await self.check_write(id, lock=True)
        why = _reason(reason)
        row = await self._active(id, fid, lock=True)
        self.uow.set_reason(f"file removed: {row.name} ({size_words(row.size)}) — {why}")
        self._remove(row, why)
        await self.uow.session.flush()
        return {"id": row.id, "removed": True}

    def _remove(self, row: Any, why: str) -> None:
        a = self.uow.actor
        row.removed_at = clock().now()
        row.removed_by_id = a.user_id
        row.removed_by_name = a.name
        row.remove_reason = why[:REASON_MAX + 100]

    # ── history (Q8) ─────────────────────────────────────────────────────────
    def history_ids(self, id: int) -> Any:
        """The record's files' ids (removed ones too): the History reads their audit rows beside the record's."""
        m = self.m
        return select(cast(m.id, String)).where(self._of(id))


def _note(note: str | None) -> str | None:
    return (one_line(note, NOTE_MAX) or None) if note is not None else None


def _reason(reason: str | None) -> str:
    why = one_line(reason or "", REASON_MAX)
    if not why:
        raise InvalidInput("record_file.reason", "Say why the file is removed.", {"field": "reason"})
    return why


__all__ = ["DEFAULT_MAX_BYTES", "DEFAULT_MAX_COUNT", "DEFAULT_MAX_RECORD_BYTES", "FIELD", "FORM_ALLOWANCE",
           "NOTE_PART_MAX", "Caps", "FilesOf", "RecordFiles", "counted", "scanner", "size_words", "too_large",
           "use_scanner"]
