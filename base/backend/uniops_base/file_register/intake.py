"""The intake pass: one SFTP connection's run, read into the file register (docs/design/file-register.md §4).

For each listed file, oldest first:

    already here (connection, name, size, modified time)  → nothing downloaded
    younger than the connection's stable_seconds           → too new: the next pass reads it
    listed over the size cap                               → a FAILED identity row "too large", nothing downloaded
    downloaded with a bounded read (at most cap + 1 bytes) → over the cap after all: the same FAILED row
    the module's classify: not ours                        → a SKIPPED identity row; the file left where it is
    bytes already stored                                   → a DUPLICATE identity row
    otherwise                                              → stored: PENDING, or FAILED when the module cannot read it
    → its unit commits → after read: a file read, or a duplicate, to the archive folder when the connection says so; a
      file nobody could read to its error folder when it has one (never the archive: that means done), else left

Each file is its own unit of work: one bad file never stops the pass. A download that fails makes no row (the next pass
tries it again). A move the write guard refuses is logged "would have written" and the file stays. A refused login
part-way through propagates: the scheduler latches the connection. Every line of the log is words or an error's TYPE.
listed = too_new + already_here + not_ours + stored + duplicates + failed (the pass report balances)."""
from __future__ import annotations

import hashlib
import posixpath
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import asdict, dataclass
from datetime import timedelta
from typing import Any

from sqlalchemy import select

from uniops_base.actors import SYSTEM_ACTOR
from uniops_base.clock import clock
from uniops_base.connections.models import MOVE
from uniops_base.file_register import run_log
from uniops_base.file_register.models import (
    CONNECTION, DUPLICATE, FAILED, IN, PENDING, SKIPPED, UNKNOWN, ERROR, INFO, WARNING,
)
from uniops_base.guard import Suppressed
from uniops_base.jobs import RunSummary
from uniops_base.pipeline import isolated
from uniops_base.sftp import SftpAuthFailed, readable
from uniops_base.tasks.kinds import open_task

STEP = "intake"
DEFAULT_MAX_BYTES = 20 * 1024 * 1024


@dataclass(frozen=True)
class Classified:
    """What the module says a file is (from its bytes and name)."""
    kind: str = UNKNOWN
    ours: bool = True
    readable: bool = True
    problem: str | None = None  # why it cannot be read, in words


@dataclass
class PassReport:
    listed: int = 0
    too_new: int = 0
    already_here: int = 0
    not_ours: int = 0
    stored: int = 0
    duplicates: int = 0
    failed: int = 0

    @property
    def balanced(self) -> bool:
        return self.listed == self.too_new + self.already_here + self.not_ours + self.stored + self.duplicates + self.failed

    def text(self) -> str:
        parts = [f"{n} {label}" for n, label in ((self.stored, "stored"), (self.duplicates, "duplicate"),
                                                 (self.not_ours, "not ours"), (self.already_here, "already here"),
                                                 (self.too_new, "too new"), (self.failed, "failed")) if n]
        return f"{self.listed} listed" + (f": {', '.join(parts)}" if parts else "")


def max_bytes(environ: Mapping[str, str], prefix: str) -> int:
    """`<PREFIX>_FILES_MAX_BYTES`, read at call time; not a positive whole number: the default."""
    raw = (environ.get(f"{prefix}_FILES_MAX_BYTES") or "").strip()
    return int(raw) if raw.isdigit() and int(raw) > 0 else DEFAULT_MAX_BYTES


def _megabytes(n: int) -> str:
    return f"{n / (1024 * 1024):.1f} MB" if n >= 1024 * 1024 else f"{n} bytes"


Classify = Callable[[bytes, str], Classified]
Process = Callable[[Any, Any, bytes, Classified], Awaitable[None]]


async def link(session: Any, link_model: type, file_id: int, record_type: str, key: Any) -> bool:
    """The file belongs to the record, once: a file read again links nothing twice. True: a new link."""
    exists = (await session.execute(select(link_model.id).where(
        link_model.file_id == file_id, link_model.record_type == record_type,
        link_model.record_key == str(key)))).first()
    if exists is not None:
        return False
    session.add(link_model(file_id=file_id, record_type=record_type, record_key=str(key)))
    await session.flush()
    return True


class FileRegister:
    """The module's file register: its three models and what a file means to it. `classify(bytes, name)`; `process(uow,
    file, bytes, classified)` runs in a stored file's own unit (link it, move its status on). The app's unit of work
    factory is set by files_module's setup."""

    def __init__(self, *, file_model: type, link_model: type, log_model: type, classify: Classify,
                 environ: Mapping[str, str], prefix: str, process: Process | None = None,
                 unreadable_kind: Any | None = None) -> None:
        self.file_model, self.link_model, self.log_model = file_model, link_model, log_model
        self.classify, self.process, self.environ, self.prefix = classify, process, environ, prefix
        self.unreadable_kind = unreadable_kind
        self.uow_factory: Any = None

    # ── one pass ──────────────────────────────────────────────────────────────
    async def intake(self, conn: Any, run: Any, sftp: Any) -> RunSummary:
        """The SFTP kind's run (sftp_kind(run=register.intake))."""
        run_id = getattr(run, "id", None)
        report = PassReport()
        if not getattr(conn, "can_read", True) or not conn.inbound_folder:
            return RunSummary(counts={"text": "reading is off"})  # type: ignore[dict-item]
        try:
            files = await sftp.list(conn, conn.inbound_folder)
        except SftpAuthFailed:
            raise
        except Exception as e:
            await self._log_alone(ERROR, f"{conn.name}: listing {conn.inbound_folder} failed: {readable(e)}", conn,
                                  run_id, context={"error_type": type(e).__name__})
            raise
        report.listed = len(files)
        cap = max_bytes(self.environ, self.prefix)
        cutoff = clock().now() - timedelta(seconds=conn.stable_seconds or 0)
        for f in sorted(files, key=lambda f: (f.modified_at or cutoff, f.name)):
            outcome = await self._one(conn, f, cutoff, cap, run_id, sftp)
            setattr(report, outcome, getattr(report, outcome) + 1)
        counts: dict[str, Any] = {**asdict(report), "text": report.text()}
        return RunSummary(counts=counts, partial=report.failed > 0)

    async def _one(self, conn: Any, f: Any, cutoff: Any, cap: int, run_id: int | None, sftp: Any) -> str:
        if await self._already_here(conn, f):
            return "already_here"
        if f.modified_at is not None and f.modified_at > cutoff:
            return "too_new"
        if f.size is not None and f.size > cap:
            return await self._too_large(conn, f, f.size, cap, run_id)
        try:
            data = await sftp.get(conn, f.path, limit=cap)
        except SftpAuthFailed:
            raise
        except Exception as e:  # noqa: BLE001 — one file never stops the pass; tried again on the next
            await self._log_alone(ERROR, f"{conn.name}: {f.name} could not be downloaded: {readable(e)}", conn, run_id,
                                  context={"file": f.name, "error_type": type(e).__name__})
            return "failed"
        if len(data) > cap:
            return await self._too_large(conn, f, len(data), cap, run_id)
        sha = hashlib.sha256(data).hexdigest()
        try:
            c = self.classify(data, f.name)
        except Exception as e:  # noqa: BLE001 — the module's classify failing: kept as a file nobody could read
            c = Classified(readable=False, problem=f"it could not be classified ({type(e).__name__})")
        outcome = await isolated(f"{conn.name}:{f.name}", lambda uow: self._store(uow, conn, f, data, sha, c, run_id),
                                 uow_factory=self.uow_factory, log=self._store_failed(conn, f, run_id))
        if not outcome.ok:
            await self._to_error_folder(conn, f, run_id, sftp)
            return "failed"
        result, file_id, done = outcome.result
        if result in ("stored", "duplicates"):
            if done:
                await self._after_read(conn, f, file_id, run_id, sftp)
            else:  # unreadable: never to the archive ("done"); to the error folder when there is one, else left
                await self._to_error_folder(conn, f, run_id, sftp, file_id)
        return result

    async def _already_here(self, conn: Any, f: Any) -> bool:
        m = self.file_model
        async with self.uow_factory(SYSTEM_ACTOR) as uow:
            return (await uow.session.execute(select(m.id).where(
                m.direction == IN, m.connection_id == conn.id, m.remote_name == f.name, m.size == f.size,
                m.remote_mtime == f.modified_at).limit(1))).scalar_one_or_none() is not None

    def _row(self, conn: Any, f: Any, **kw: Any) -> Any:
        return self.file_model(direction=IN, origin=CONNECTION, connection_id=conn.id, remote_name=f.name, size=f.size,
                               remote_mtime=f.modified_at, **kw)

    async def _too_large(self, conn: Any, f: Any, size: int, cap: int, run_id: int | None) -> str:
        why = f"too large: {_megabytes(size)}, over this server's limit of {_megabytes(cap)}; it was not downloaded"

        async def store(uow: Any) -> None:
            row = self._row(conn, f, status=FAILED, error=why, has_content=False)
            uow.session.add(row)
            await uow.session.flush()
            await run_log.write(uow.session, self.log_model, WARNING, STEP, f"{conn.name}: {f.name} is {why}",
                                run_id=run_id, connection_id=conn.id, file_id=row.id)
            self._task(uow, row)

        await isolated(f"{conn.name}:{f.name}", store, uow_factory=self.uow_factory, log=self._store_failed(conn, f, run_id))
        return "failed"

    async def _store(self, uow: Any, conn: Any, f: Any, data: bytes, sha: str, c: Classified,
                     run_id: int | None) -> tuple[str, int, bool]:
        s, m = uow.session, self.file_model
        say = lambda level, text, row: run_log.write(s, self.log_model, level, STEP, f"{conn.name}: {f.name} {text}",  # noqa: E731
                                                     run_id=run_id, connection_id=conn.id, file_id=row.id)
        if not c.ours:
            row = self._row(conn, f, kind=c.kind, sha256=sha, status=SKIPPED, error=f"not ours ({c.kind})", has_content=False)
            s.add(row)
            await s.flush()
            await say(INFO, f"is not ours ({c.kind}): left where it is", row)
            return "not_ours", row.id, False
        original = (await s.execute(select(m.id).where(m.sha256 == sha, m.content.is_not(None)).limit(1))).scalar_one_or_none()
        if original is not None:
            row = self._row(conn, f, kind=c.kind, sha256=sha, status=DUPLICATE, error=f"the same bytes as file {original}",
                            has_content=False)
            s.add(row)
            await s.flush()
            await say(INFO, f"has the same bytes as file {original}", row)
            return "duplicates", row.id, True
        row = self._row(conn, f, kind=c.kind, sha256=sha, content=data, has_content=True,
                        status=PENDING if c.readable else FAILED, error=None if c.readable else c.problem)
        s.add(row)
        await s.flush()
        await say(INFO, f"stored as {c.kind} ({_megabytes(len(data))})", row)
        if not c.readable:
            await say(WARNING, f"cannot be read: {c.problem or 'no reason given'}", row)
            self._task(uow, row)
        elif self.process is not None:
            await self.process(uow, row, data, c)
        return "stored", row.id, c.readable and row.status != FAILED  # the module's process may fail it too

    def _task(self, uow: Any, row: Any) -> None:
        if self.unreadable_kind is not None:
            open_task(uow, self.unreadable_kind, row)

    def _store_failed(self, conn: Any, f: Any, run_id: int | None) -> Callable[[Any], Awaitable[None]]:
        async def log(o: Any) -> None:
            await self._log_alone(ERROR, f"{conn.name}: {f.name} could not be stored ({o.error_type})", conn, run_id,
                                  context={"file": f.name, "error_type": o.error_type})
        return log

    async def _move(self, conn: Any, f: Any, folder: str, run_id: int | None, file_id: int | None, sftp: Any) -> None:
        dst = posixpath.join(folder, f.name)
        try:
            await sftp.move(conn, f.path, dst)
            await self._log_alone(INFO, f"{conn.name}: {f.name} moved to {folder}", conn, run_id, file_id=file_id)
        except Suppressed:
            await self._log_alone(INFO, f"{conn.name}: would have written: move {f.name} to {folder} (writing is not "
                                  "allowed here); the file stays", conn, run_id, file_id=file_id)
        except SftpAuthFailed:
            raise
        except Exception as e:  # noqa: BLE001 — after read is best effort: the file is stored
            await self._log_alone(WARNING, f"{conn.name}: {f.name} could not be moved to {folder}: {readable(e)}", conn,
                                  run_id, file_id=file_id, context={"error_type": type(e).__name__})

    async def _after_read(self, conn: Any, f: Any, file_id: int, run_id: int | None, sftp: Any) -> None:
        if conn.after_read == MOVE and conn.processed_folder:
            await self._move(conn, f, conn.processed_folder, run_id, file_id, sftp)

    async def _to_error_folder(self, conn: Any, f: Any, run_id: int | None, sftp: Any, file_id: int | None = None) -> None:
        if conn.error_folder:
            await self._move(conn, f, conn.error_folder, run_id, file_id, sftp)

    async def _log_alone(self, level: str, message: str, conn: Any, run_id: int | None, **kw: Any) -> None:
        await run_log.write_alone(self.uow_factory, self.log_model, level, STEP, message, run_id=run_id,
                                  connection_id=conn.id, **kw)


__all__ = ["DEFAULT_MAX_BYTES", "STEP", "Classified", "FileRegister", "PassReport", "link", "max_bytes"]
