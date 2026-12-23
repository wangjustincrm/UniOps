"""Printing a record (docs/design/record-pdf.md §5–§7, §12): "Print / PDF" on any resource that declares it.

    class ContactService(CrudService[...]):
        resource = Resource(path="/contacts", print=RecordPrint(name=("name",)))
        async def print_document(self, view: PrintView) -> Document: ...

`POST {path}/{id}/print.pdf` (crud_router; a POST: it writes a History line, so it needs the session CSRF token), in
this order:

1. the record read as this person (`service.get`: its read key, its data rules; not visible: 404, nothing printed);
2. the declaration's stricter key, if any (403);
3. the module's builder gets a `PrintView`, never the ORM row: the read row as this person receives it (hidden fields
   absent, sensitive and masked fields masked: MaskedRead), its files and its History through their own checks;
4. the document shaped and counted (a value cut, a table cut and counted; too many blocks, rows or characters:
   refused before any drawing starts);
5. drawn by the bound renderer in a worker thread: at most RENDER_SLOTS at once in the process, waiting `wait` seconds
   for a slot, answered after `seconds` (a thread cannot be killed: its slot is given back only when it really ends);
   past `pages` or `bytes`: refused;
6. the request's audit row names the record and the document (never a value, never the file name), and the record's
   History gets "printed" with the document's title; the file name holds only what the person sees whole.

The answer is always an attachment with the download headers (CSP sandbox): the web shows it from a blob.
"""
from __future__ import annotations

import asyncio
import re
import threading
import unicodedata
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from sqlalchemy import insert

from uniops_base import security
from uniops_base.authorization import authorize, may, note_action
from uniops_base.clock import clock
from uniops_base.correlation import current as current_correlation
from uniops_base.documents.model import Document
from uniops_base.documents.port import (DEFAULT_LIMITS, DocumentTooLarge, Rendered, RenderLimits, check, renderer,
                                        shape)
from uniops_base.errors import BusinessError
from uniops_base.field_access import level
from uniops_base.record_files.types import clean_name
from uniops_base.records import record_type_of
from uniops_base.request_log import current_route
from uniops_base.sensitive import sensitive_of

PRINT_PATH = "print.pdf"
PRINTED = "print"          # the History row's action (the trail's `action`, at most 20 characters)
RENDER_SLOTS = 2           # drawings at once in this process (§7)
NAME_MAX = 120             # the file name's characters before ".pdf"
HISTORY_LINES = 20


@dataclass(frozen=True)
class RecordPrint:
    """A record type that prints (Resource.print). `method`: the service's async (view: PrintView) -> Document. `name`:
    the fields whose values may make the file name's last part (only those the person sees whole). `permission`: a key
    beyond reading the record (None: who may read it may print it). `limits`: lower than the defaults, never higher."""
    method: str = "print_document"
    name: tuple[str, ...] = ()
    permission: str | None = None
    limits: RenderLimits = DEFAULT_LIMITS

    def __post_init__(self) -> None:
        if over := self.limits.within(DEFAULT_LIMITS):
            raise ValueError(f"RecordPrint: limits above the defaults: {over}")


# ── what the builder sees ──────────────────────────────────────────────────────

@dataclass
class PrintView:
    """The record as this person may see it, and nothing else."""
    id: int
    values: Mapping[str, Any]          # the read row as the person receives it (JSON): hidden fields absent
    printed_by: str
    printed_at: datetime
    _svc: Any = field(repr=False)

    def shown(self, name: str) -> bool:
        """Whether the field is printed at all (a hidden field leaves no label behind)."""
        return name in self.values

    def get(self, name: str, default: Any = None) -> Any:
        return self.values.get(name, default)

    def whole(self, name: str) -> bool:
        """Whether the person sees the field's value whole (shown, not masked, not a sensitive path)."""
        svc = self._svc
        return (self.shown(name) and level(svc.field_plan(), name) not in ("hidden", "masked")
                and name not in sensitive_of(svc.repo_cls.model))

    async def files(self) -> list[dict[str, Any]]:
        """The record's files (names, sizes, who added them; never the bytes); none when it takes none or the person may
        not see them."""
        svc = self._svc
        if svc.resolved().attachments is None:
            return []
        files = svc.files_of()
        if files.level() == "hidden":
            return []
        return await files.list(self.id)

    async def history(self, limit: int = HISTORY_LINES) -> list[Any]:
        """The newest History entries as the History tab shows them (masked, hidden fields withheld)."""
        svc = self._svc
        if not svc.resolved().history:
            return []
        return (await svc.history(self.id))[:limit]


# ── drawing slots ──────────────────────────────────────────────────────────────

class Busy(Exception):
    def __init__(self, why: str) -> None:   # "slots": none free in time; "timeout": the drawing took too long
        super().__init__(why)
        self.why = why


class Gate:
    """At most `slots` drawings at once in the process. A slot is taken before the thread starts and given back by the
    thread itself when it ends, even after its request was answered 503 (a thread cannot be killed)."""

    def __init__(self, slots: int = RENDER_SLOTS) -> None:
        self.slots = slots
        self._sem = threading.BoundedSemaphore(slots)
        self._lock = threading.Lock()
        self.busy = 0

    async def run(self, fn: Callable[[], Rendered], *, wait: float, seconds: float) -> Rendered:
        loop = asyncio.get_running_loop()
        until = loop.time() + wait
        while not self._sem.acquire(blocking=False):
            if loop.time() >= until:
                raise Busy("slots")
            await asyncio.sleep(0.02)
        with self._lock:
            self.busy += 1

        def job() -> Rendered:
            try:
                return fn()
            finally:
                with self._lock:
                    self.busy -= 1
                self._sem.release()
        try:
            fut = loop.run_in_executor(None, job)
        except BaseException:
            with self._lock:
                self.busy -= 1
            self._sem.release()
            raise
        try:
            return await asyncio.wait_for(asyncio.shield(fut), seconds)
        except TimeoutError:
            fut.add_done_callback(lambda f: f.cancelled() or f.exception())  # its end is not waited for, nor lost
            raise Busy("timeout") from None


GATE = Gate()


# ── the print ──────────────────────────────────────────────────────────────────

WHAT = {"blocks": "parts", "rows": "table rows", "chars": "characters", "pages": "pages", "bytes": "bytes"}


def _too_large(e: DocumentTooLarge) -> BusinessError:
    return BusinessError("print.too_large",
                         f"This document is too large to print: more than {e.limit:,} {WHAT.get(e.what, e.what)}.",
                         {"what": e.what, "limit": e.limit}, status_code=422)


def _busy(b: Busy) -> BusinessError:
    words = ("Other documents are being printed now. Try again in a moment." if b.why == "slots" else
             "The document took too long to make. Try again later.")
    return BusinessError("print.busy", words, {"reason": b.why}, status_code=503)


async def print_record(svc: Any, id: int) -> tuple[str, bytes, str]:
    """(file name, bytes, media type) of the record's document for this person."""
    decl: RecordPrint = svc.resolved().print
    r = renderer()
    if r is None:
        raise RuntimeError("no document renderer is bound (documents.use_renderer at the composition root)")
    row = await svc.get(id)                          # 1. its read key and data rules: 404 when not visible
    if decl.permission:
        await authorize(svc.uow, decl.permission)    # 2.
    view = PrintView(id, row.model_dump(mode="json"), svc.actor.name, clock().now(), svc)
    doc: Document = await getattr(svc, decl.method)(view)   # 3.
    limits = decl.limits
    doc = shape(doc, limits)                         # 4.
    try:
        check(doc, limits)
        made = await GATE.run(lambda: r.render(doc, limits=limits), wait=limits.wait, seconds=limits.seconds)  # 5.
        if len(made.data) > limits.bytes:
            raise DocumentTooLarge("bytes", limits.bytes, len(made.data))
    except DocumentTooLarge as e:
        await _refused(svc, id, doc, "print.too_large", e.what)
        raise _too_large(e) from None
    except Busy as b:
        await _refused(svc, id, doc, "print.busy", b.why)
        raise _busy(b) from None
    name = file_name(svc, decl, doc, view, r.extension)
    rt = record_type_of(svc.repo_cls.model)
    note_action(type(svc).__name__, "record_printed")  # 6.
    from uniops_base.auditing.scope import current_scope
    if (scope := current_scope()) is not None:
        scope.log.extra["record_print"] = {"record_type": rt.key if rt else svc.repo_cls.model.__tablename__,
                                           "id": id, "document": doc.title, "pages": made.pages,
                                           "bytes": len(made.data), "renderer": r.name}
    await history_line(svc, id, doc.title)
    return name, made.data, r.media_type


async def allowed(svc: Any) -> dict[str, Any] | None:
    """/meta's `capabilities.print`."""
    decl: RecordPrint | None = svc.resolved().print
    if decl is None:
        return None
    r = renderer()
    return {"path": PRINT_PATH, "media_type": r.media_type if r else "application/pdf",
            "allowed": await may(svc.uow, decl.permission) if decl.permission else True}


# ── the file name ──────────────────────────────────────────────────────────────

_UNSAFE = re.compile(r"[^\w.\-]+")


def _part(value: Any) -> str:
    s = clean_name(unicodedata.normalize("NFC", str(value)))   # controls and invisible marks gone
    return _UNSAFE.sub("_", s).strip("._-")


def file_name(svc: Any, decl: RecordPrint, doc: Document, view: PrintView, ext: str) -> str:
    """`<Title>-<number>[-<name>].pdf`: the name part only from fields the person sees whole (never a hidden or a masked
    value, which the page itself does not show)."""
    parts = [_part(doc.title), _part(doc.number)]
    parts += [_part(view.get(f)) for f in decl.name if view.whole(f) and view.get(f) not in (None, "")]
    stem = "-".join(p for p in parts if p)[:NAME_MAX].strip("._-") or "document"
    return f"{stem}.{ext}"


# ── the History line, the refusals ─────────────────────────────────────────────

async def history_line(svc: Any, id: int, title: str) -> None:
    """"Printed <title>" in the record's History: who, when, which document; never a value."""
    trail = getattr(getattr(svc.uow, "audit", None), "model", None)
    if trail is None:
        return
    a = svc.actor
    row: dict[str, Any] = {"at": clock().now(), "user_id": a.user_id, "user_name": a.name, "action": PRINTED,
                           "entity": svc.repo_cls.model.__tablename__, "entity_id": str(id), "before": None,
                           "after": {"document": title}, "reason": None}
    if "impersonator_user_id" in trail.__table__.c:
        row["impersonator_user_id"] = getattr(a, "impersonator_id", None)
        row["impersonator_name"] = getattr(a, "impersonator_name", None)
    from uniops_base.auditing.scope import current_scope
    if (scope := current_scope()) is not None and "audit_log_id" in trail.__table__.c:
        row["audit_log_id"] = scope.log.id
    await svc.s.execute(insert(trail.__table__).values(**row))


async def _refused(svc: Any, id: int, doc: Document, code: str, what: str) -> None:
    a = svc.actor
    rt = record_type_of(svc.repo_cls.model)
    ip = getattr(getattr(a, "network", None), "ip", None)
    await security.record(security.SecurityEvent(
        action="record_print_refused", user_id=str(a.user_id) if a.user_id else None, user_name=a.name, role=a.role,
        route=current_route(), correlation_id=current_correlation(), client_ip=str(ip) if ip is not None else None,
        detail={"record_type": rt.key if rt else svc.repo_cls.model.__tablename__, "id": id, "document": doc.title,
                "code": code, "what": what, **security.login_as(a)}))


def check_printing(services: list[type]) -> list[str]:
    """Start-up: a printable resource needs a bound renderer and its builder method."""
    problems = []
    for s in services:
        decl = s.resolved().print if hasattr(s, "resolved") else None
        if decl is None:
            continue
        if renderer() is None:
            problems.append(f"{s.__name__}: prints, but no document renderer is bound (documents.use_renderer)")
        if not callable(getattr(s, decl.method, None)):
            problems.append(f"{s.__name__}: prints with {decl.method!r}, which it does not have")
    return problems
