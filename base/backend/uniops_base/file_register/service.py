"""The file register, the runs and the run log over HTTP (docs/design/file-register.md §5).

Keys: `files.read` (the Files list and a file's record, its links and log lines; not its bytes), `files.content.read`
(download the original: always saved in the audit log as an action, always an attachment), `files.retry` (Read again,
Ignore), `runs.read` (the Runs list and the Run log). Nothing here is exported."""
# No `from __future__ import annotations`: FastAPI must see the closures' real types.
from collections.abc import Callable, Sequence
from datetime import datetime
from typing import Any

from pydantic import BaseModel, ConfigDict
from sqlalchemy import exists, func, select

from uniops_base.authorization import authorize, requires
from uniops_base.bulk_actions import Action, ActionRegistry
from uniops_base.errors import BusinessError
from uniops_base.file_register.intake import Classified, FileRegister
from uniops_base.file_register.models import (
    DIRECTIONS, DUPLICATE, FAILED, IN, IN_FILE, IN_STATUSES, LEVELS, ORIGINS, OUT, OUT_STATUSES, PENDING, SKIPPED,
    SUPPRESSED, UNKNOWN,
)
from uniops_base.jobs import scope_names
from uniops_base.permissions import PermissionDefinitionProvider
from uniops_base.query import FilterRule, parse_bool
from uniops_base.record_types import Ref
from uniops_base.records import record_type_of
from uniops_base.repository import Repository
from uniops_base.resource import RecordFile, Resource
from uniops_base.sentences import one_line
from uniops_base.services import ReadOnlyService
from uniops_base.tasks.kinds import close_task
from uniops_base.tasks.service import Describer, RecordRef
from uniops_base.views import Preset

FILES_READ = "files.read"
FILES_CONTENT_READ = "files.content.read"
FILES_RETRY = "files.retry"
RUNS_READ = "runs.read"
MAX_LINKS = 50
REASON_MAX = 300
OCTET = "application/octet-stream"
RUN_STATUSES = ("RUNNING", "SUCCEEDED", "PARTIAL", "FAILED")


class FilesPermissions(PermissionDefinitionProvider):
    def define(self, ctx):
        g = ctx.group("files", "Files and runs")
        read = g.add(FILES_READ, "View the files received and sent: where from, what became of them, the records they "
                                 "belong to (not their contents)", sort=1)
        read.child(FILES_CONTENT_READ, "Download a file's original contents (each download is recorded)", sort=2)
        read.child(FILES_RETRY, "Read a received file again, or ignore it with a reason", sort=3)
        g.add(RUNS_READ, "View the runs of scheduled jobs and the run log", sort=4)


class FileRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    direction: str
    origin: str
    connection_id: int | None = None
    kind: str
    remote_name: str | None = None
    size: int | None = None
    remote_mtime: datetime | None = None
    sha256: str | None = None
    has_content: bool
    status: str
    error: str | None = None
    replaced_by_id: int | None = None
    sent_at: datetime | None = None
    created_at: datetime
    links: list[RecordRef] = []
    links_total: int = 0
    no_link_reason: str | None = None


class RunRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    job: str
    scope: str | None = None
    trigger: str
    status: str
    started_at: datetime
    heartbeat_at: datetime
    finished_at: datetime | None = None
    summary: dict | None = None
    error: str | None = None
    # the scope in words (jobs.scope_names): a connection's name only for a reader who may open connections, else None
    # and the page keeps "connection:1"
    scope_label: str | None = None


class LogRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    at: datetime
    run_id: int | None = None
    level: str
    step: str
    message: str
    connection_id: int | None = None
    file_id: int | None = None
    record_type: str | None = None
    record_key: str | None = None
    # in words, for the page (UX 9), filled per page: the file's name only for a reader who may open it (else None, and
    # the page keeps "#4"); the run's job and start (the page needs runs.read already)
    file_title: str | None = None
    run_job: str | None = None
    run_started_at: datetime | None = None


def no_link_reason(r: FileRead) -> str:
    """Why a file belongs to no record, from what is stored about it."""
    if r.status == DUPLICATE:
        return r.error or "A duplicate of a file already received"
    if r.status == SKIPPED:
        return r.error or "Skipped"
    if r.status == FAILED:
        return f"Not read: {r.error}" if r.error else "Not read"
    if r.status == PENDING:
        return "Not read yet"
    return "It belongs to no record"


def _stuck(f: Any) -> bool:
    """A received file nobody could read: FAILED, or still PENDING with no kind."""
    return f.direction == IN and (f.status == FAILED or (f.status == PENDING and f.kind == UNKNOWN))


def file_repository(file_model: type, link_model: type) -> type:
    m = file_model
    not_linked = ~exists().where(link_model.file_id == m.id)

    class FileRepository(Repository):
        model = file_model
        display_only = {"has_content": "whether the file's bytes are kept", "links": "named for each reader",
                        "links_total": "read with its links", "no_link_reason": "worked out when read"}
        search_fields = ("remote_name", "sha256", "error")
        list_fields = ("id", "direction", "origin", "connection_id", "kind", "remote_name", "size", "remote_mtime",
                       "sha256", "status", "error", "sent_at", "created_at")
        filterable = {"not_linked": FilterRule(not_linked, kind="bool", cast=parse_bool)}
        meta_hidden = ("not_linked",)
        labels = {"remote_name": "File", "remote_mtime": "Modified on the server", "sha256": "SHA-256",
                  "connection_id": "Connection", "created_at": "Received or made", "size": "Bytes"}
        enums = {"direction": DIRECTIONS, "origin": ORIGINS, "status": tuple(dict.fromkeys((*IN_STATUSES, *OUT_STATUSES)))}
        default_sort = ("-created_at",)
        groupable = ("direction", "origin", "kind", "status", "connection_id")
        presets = (
            Preset("all", "All"),
            Preset("received_failed", "Received, failed", {"filters": [
                {"field": "direction", "op": "eq", "value": IN}, {"field": "status", "op": "eq", "value": FAILED}]}),
            Preset("duplicates_not_ours", "Duplicates and not ours", {"filters": [
                {"field": "status", "op": "in", "value": [DUPLICATE, SKIPPED]}]}),
            Preset("sent", "Sent", {"filters": [{"field": "direction", "op": "eq", "value": OUT}]}),
            Preset("not_delivered", "Sent, not delivered", {"filters": [
                {"field": "direction", "op": "eq", "value": OUT}, {"field": "status", "op": "in", "value": [FAILED, SUPPRESSED]}]}),
            Preset("not_linked", "Not linked", {"filters": [{"field": "not_linked", "op": "eq", "value": "true"}]}),
        )

    return FileRepository


def run_repository(run_model: type, jobs: Sequence[tuple[str, str]] = ()) -> type:
    class RunRepository(Repository):
        model = run_model
        list_fields = ("id", "job", "scope", "trigger", "status", "started_at", "heartbeat_at", "finished_at", "error")
        display_only = {"summary": "the run's counts, in its record"}
        labels = {"scope": "For", "started_at": "Started", "finished_at": "Finished", "heartbeat_at": "Last heartbeat"}
        enums = {"trigger": ("SCHEDULE", "MANUAL"), "status": RUN_STATUSES}
        default_sort = ("-started_at",)
        groupable = ("job", "scope", "trigger", "status")
        table_settings = {"schema": 1, "live": {"in_progress": [{"field": "status", "op": "eq", "value": "RUNNING"}],
                                                "stop_after_quiet_minutes": None}}
        presets = (Preset("all", "All"),
                   Preset("failed", "Failed or partial", {"filters": [{"field": "status", "op": "in", "value": ["FAILED", "PARTIAL"]}]}),
                   *(Preset(f"job_{j}", label, {"filters": [{"field": "job", "op": "eq", "value": j}]}) for j, label in jobs))

    return RunRepository


def log_repository(log_model: type, file_model: type | None = None) -> type:
    # A line's file is a record of the register's own type: /meta says whether this reader holds the type's read key
    # (ref_access: the key only), and the list links it only then (end of v1, item 3). Data rules apply on the file's
    # own page, which answers 404 for a file outside them. Its run is no server record type.
    rt = record_type_of(file_model) if file_model is not None else None

    class LogRepository(Repository):
        model = log_model
        refs = {"file_id": Ref(rt.key, registry=file_model.__record_registry__)} if rt is not None else {}
        search_fields = ("message",)
        list_fields = ("id", "at", "run_id", "level", "step", "connection_id", "file_id", "record_type", "record_key",
                       "message")
        labels = {"run_id": "Run", "file_id": "File", "connection_id": "Connection", "record_key": "Record"}
        enums = {"level": LEVELS}
        default_sort = ("-at", "-id")
        groupable = ("level", "step", "run_id", "connection_id")
        presets = (Preset("all", "All"),
                   Preset("errors", "Errors", {"filters": [{"field": "level", "op": "eq", "value": "ERROR"}]}),
                   Preset("warnings", "Warnings", {"filters": [{"field": "level", "op": "eq", "value": "WARNING"}]}))

    return LogRepository


def build(register: FileRegister, *, run_model: type, link_types: Sequence[type] = (), path: str = "/files",
          runs_path: str = "/runs", log_path: str = "/run-log", jobs: Sequence[tuple[str, str]] = (),
          content_permission: Callable[[str], str | None] | None = None,
          connection_model: type | None = None) -> tuple[type, type, type]:
    """The Files, Runs and Run log services over the module's own models."""
    FileRepo = file_repository(register.file_model, register.link_model)
    Link = register.link_model
    types = {rt.key: rt for rt in (record_type_of(t) for t in link_types) if rt is not None}

    async def read_again_check(uow: Any, f: Any) -> BusinessError | None:  # noqa: ARG001
        if not _stuck(f):
            return BusinessError("file.not_stuck", f"only a received file nobody could read (it is {f.status})")
        if not f.has_content:
            return BusinessError("file.no_content", "it was never downloaded: there is nothing to read again")
        return None

    async def ignore_check(uow: Any, f: Any) -> BusinessError | None:  # noqa: ARG001
        return None if _stuck(f) else BusinessError("file.not_stuck", f"only a received file nobody could read (it is {f.status})")

    def close(uow: Any, f: Any) -> None:
        if register.unreadable_kind is not None:
            close_task(uow, register.unreadable_kind, f)

    async def read_again(uow: Any, f: Any, data: Any, ctx: Any) -> None:  # noqa: ARG001
        content = (await uow.session.execute(select(register.file_model.content)
                                             .where(register.file_model.id == f.id))).scalar_one()
        try:
            c = register.classify(bytes(content), f.remote_name or "")
        except Exception as e:  # noqa: BLE001
            c = Classified(readable=False, problem=f"it could not be classified ({type(e).__name__})")
        uow.set_reason("read again")
        f.kind = c.kind
        if not c.readable:
            f.error = c.problem
            ctx.problem = f"It still cannot be read: {c.problem or 'no reason given'}"
            return
        f.error = None
        if f.status == FAILED:
            IN_FILE.transition(f, PENDING, actor=uow.actor, events=uow.events, reason="read again")
        close(uow, f)
        if register.process is not None:
            await register.process(uow, f, bytes(content), c)

    async def ignore(uow: Any, f: Any, data: Any, ctx: Any) -> None:  # noqa: ARG001
        why = one_line(ctx.reason, REASON_MAX)
        uow.set_reason(f"ignored: {why}")
        IN_FILE.transition(f, SKIPPED, actor=uow.actor, events=uow.events, reason=why)
        f.error = one_line(f"Ignored by {uow.actor.name}: {why}", 1000)
        close(uow, f)

    actions = ActionRegistry(FileRepo, [
        Action("read_again", label="Read again", permission=FILES_RETRY, check=read_again_check, run=read_again,
               context=True, bulk=False, versioned=False,
               confirm="The file is read again from its stored bytes; nothing is downloaded or sent."),
        Action("ignore", label="Ignore", permission=FILES_RETRY, check=ignore_check, run=ignore, context=True,
               bulk=False, versioned=False, reason="required"),
    ])

    class FileService(ReadOnlyService):
        repo_cls = FileRepo
        read_schema = FileRead
        read_permission = FILES_READ
        resource = Resource(path=path, tags=("files",), export=False, suggest=False, history=True, actions=actions,
                            files=(RecordFile("original", "original", media_type=OCTET, inline=False, audited=True,
                                              permission=FILES_CONTENT_READ),))

        async def enrich(self, rows: list[FileRead], entities: list[Any]) -> None:
            ids = [r.id for r in rows]
            if not ids:
                return
            s = self.uow.session
            ranked = (select(Link.file_id, Link.record_type, Link.record_key,
                             func.row_number().over(partition_by=Link.file_id, order_by=Link.id).label("n"),
                             func.count().over(partition_by=Link.file_id).label("total"))
                      .where(Link.file_id.in_(ids)).subquery())
            got: dict[int, list[tuple[str, str]]] = {}
            totals: dict[int, int] = {}
            for fid, rtype, key, _n, total in (await s.execute(select(ranked).where(ranked.c.n <= MAX_LINKS))).all():
                got.setdefault(fid, []).append((rtype, key))
                totals[fid] = total
            names = Describer(self.uow, None)
            titles: dict[str, dict[str, Any]] = {}
            for rtype in {t for refs in got.values() for t, _ in refs}:
                rt = types.get(rtype)
                if rt is not None and await names.may_open(rt):
                    titles[rtype] = await names._titles(rt, sorted({k for refs in got.values() for t, k in refs if t == rtype}))
            for r in rows:
                refs = []
                for rtype, key in got.get(r.id, []):
                    rt, found = types.get(rtype), titles.get(rtype, {}).get(key)
                    title = f"#{key}" if found is None or found is True else str(found)
                    refs.append(RecordRef(type=rtype, type_label=rt.label if rt else rtype, key=key, title=title,
                                          open=found is not None))
                r.links, r.links_total = refs, totals.get(r.id, 0)
                r.no_link_reason = None if refs else no_link_reason(r)

        @requires(FILES_CONTENT_READ)
        async def original(self, id: int) -> tuple[str, bytes]:
            """The original bytes (an attachment, never shown inline: the route answers application/octet-stream)."""
            f = await self.repo.get(id)
            extra = content_permission(f.kind) if content_permission else None
            if extra:
                await authorize(self.uow, extra)
            content = (await self.s.execute(select(register.file_model.content)
                                            .where(register.file_model.id == id))).scalar_one()
            if content is None:
                raise BusinessError("file.no_content", f"file {id} keeps no bytes of its own ({f.status})",
                                    status_code=404)
            return f.remote_name or f"file-{id}", bytes(content)

    class RunService(ReadOnlyService):
        repo_cls = run_repository(run_model, jobs)
        read_schema = RunRead
        read_permission = RUNS_READ
        resource = Resource(path=runs_path, tags=("runs",), export=False, suggest=False)

        async def enrich(self, rows: list[RunRead], entities: list[Any]) -> None:  # noqa: ARG002
            got = await scope_names(self.uow, connection_model, [r.scope for r in rows])
            for r in rows:
                r.scope_label = got.get(r.scope or "")

    file_type = record_type_of(register.file_model)

    class RunLogService(ReadOnlyService):
        repo_cls = log_repository(register.log_model, register.file_model)
        read_schema = LogRead
        read_permission = RUNS_READ
        resource = Resource(path=log_path, tags=("run log",), export=False, suggest=False)

        async def enrich(self, rows: list[LogRead], entities: list[Any]) -> None:  # noqa: ARG002
            """The page's files by name and runs by job and start: two reads per page, whatever its size. A file's name goes
            the way a file's links do (FileService.enrich): only where this reader may open the type, and only rows its
            data rules let it see."""
            file_ids = sorted({str(r.file_id) for r in rows if r.file_id is not None})
            if file_ids and file_type is not None:
                names = Describer(self.uow, None)
                titles = await names._titles(file_type, file_ids) if await names.may_open(file_type) else {}
                for r in rows:
                    got = titles.get(str(r.file_id)) if r.file_id is not None else None
                    r.file_title = got if isinstance(got, str) else None
            run_ids = {r.run_id for r in rows if r.run_id is not None}
            if run_ids:
                m = run_model
                runs = {i: (job, at) for i, job, at in (await self.s.execute(
                    select(m.id, m.job, m.started_at).where(m.id.in_(run_ids)))).all()}
                for r in rows:
                    if r.run_id in runs:
                        r.run_job, r.run_started_at = runs[r.run_id]

    return FileService, RunService, RunLogService


__all__ = ["FILES_CONTENT_READ", "FILES_READ", "FILES_RETRY", "RUNS_READ", "FileRead", "FilesPermissions", "LogRead",
           "RunRead", "build", "file_repository", "log_repository", "no_link_reason", "run_repository"]
