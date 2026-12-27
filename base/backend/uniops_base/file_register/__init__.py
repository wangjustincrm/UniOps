"""The file register, the run log and the runs (phase 2 gap 7, docs/design/file-register.md).

    class StoredFile(Record, FileRecordMixin, Base, record_type="app.file", label="File", read=FILES_READ,
                     write=FILES_RETRY, title="remote_name"):
        __tablename__ = "<prefix>_files"
    class FileLink(FileLinkMixin, Base): __tablename__ = "<prefix>_file_links"; files_table = "<prefix>_files"
    class LogEntry(RunLogMixin, Base): __tablename__ = "<prefix>_run_log"; files_table = "<prefix>_files"

    REGISTER = FileRegister(file_model=StoredFile, link_model=FileLink, log_model=LogEntry, classify=classify,
                            environ=os.environ, prefix="APP", process=process,
                            unreadable_kind=unreadable_task_kind(StoredFile, "files_clerk"))
    SFTP = sftp_kind(gateway=..., run=REGISTER.intake, ...)
    files_module(register=REGISTER, run_model=JobRun, link_types=(Contact,))

The module's setup gives the register the app's unit of work factory; its routers are Files (/files), Runs (/runs) and
the Run log (/run-log)."""
from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from uniops_base.app import ModuleDef
from uniops_base.deletion import Reference
from uniops_base.file_register import run_log
from uniops_base.file_register.intake import DEFAULT_MAX_BYTES, Classified, FileRegister, PassReport, link, max_bytes
from uniops_base.file_register.models import (
    APP, CONNECTION, DIRECTIONS, DUPLICATE, FAILED, IN, IN_FILE, OUT, OUT_FILE, PENDING, PERSON, PROCESSED, PROCESSING,
    SKIPPED, UNKNOWN, FileLinkMixin, FileRecordMixin, RunLogMixin, bind,
)
from uniops_base.file_register.service import (
    FILES_CONTENT_READ, FILES_READ, FILES_RETRY, RUNS_READ, FilesPermissions, build, file_repository, log_repository,
    run_repository,
)
from uniops_base.tasks.kinds import TaskKind


def unreadable_task_kind(file_model: type, role: str) -> TaskKind:
    return TaskKind(key="files.unreadable", label="Received file not read", model=file_model,
                    title="A received file could not be read",
                    detail="Open the file: read it again once the cause is fixed, or ignore it with a reason.",
                    ends="Closes when the file is read again or ignored", assign_role=role)


def file_lists(register: FileRegister, run_model: type) -> dict[str, type]:
    """The three lists as the application's saved views see them (views.ViewService.lists)."""
    def lst(name: str, key: str, repo: type) -> type:
        return type(name, (), {"read_permission": key, "repo_cls": repo})
    return {"files": lst("FileList", FILES_READ, _repos(register, run_model)[0]),
            "runs": lst("RunList", RUNS_READ, _repos(register, run_model)[1]),
            "run-log": lst("RunLogList", RUNS_READ, _repos(register, run_model)[2])}


_REPOS: dict[tuple[type, type], tuple[type, type, type]] = {}


def _repos(register: FileRegister, run_model: type) -> tuple[type, type, type]:
    k = (register.file_model, run_model)
    if k not in _REPOS:
        _REPOS[k] = (file_repository(register.file_model, register.link_model), run_repository(run_model),
                     log_repository(register.log_model, register.file_model))
    return _REPOS[k]


def files_module(*, register: FileRegister, run_model: type, link_types: Sequence[type] = (), name: str = "files",
                 jobs: Sequence[tuple[str, str]] = (), content_permission: Callable[[str], str | None] | None = None,
                 zones: tuple[str, ...] | None = None, connection_model: type | None = None) -> ModuleDef:
    """`connection_model`: the connections' model, so a run's "connection:<id>" reads as its name (to whom may open it)."""
    bind(register.file_model)
    files, runs, log = build(register, run_model=run_model, link_types=link_types, jobs=jobs,
                             content_permission=content_permission, connection_model=connection_model)

    def setup(app: Any) -> None:
        register.uow_factory = app.uow_factory
        app.files = register

    def router(app: Any) -> Any:
        from fastapi import APIRouter

        from uniops_base.crud_router import resource_router
        both = APIRouter()
        for svc in (files, runs, log):
            both.include_router(resource_router(svc, uow=app.get_uow))
        return both

    kinds = (register.unreadable_kind,) if register.unreadable_kind is not None else ()
    return ModuleDef(name=name, setup=setup, app_routers=(router,), permissions=FilesPermissions(), zones=zones,
                     task_kinds=kinds, references=(Reference("received file", "received files", register.link_model, read=FILES_READ),))


__all__ = ["APP", "CONNECTION", "DEFAULT_MAX_BYTES", "DIRECTIONS", "DUPLICATE", "FAILED", "FILES_CONTENT_READ",
           "FILES_READ", "FILES_RETRY", "IN", "IN_FILE", "OUT", "OUT_FILE", "PENDING", "PERSON", "PROCESSED",
           "PROCESSING", "RUNS_READ", "SKIPPED", "UNKNOWN", "Classified", "FileLinkMixin", "FileRecordMixin",
           "FileRegister", "PassReport", "RunLogMixin", "bind", "file_lists", "files_module", "link", "max_bytes", "run_log",
           "unreadable_task_kind"]
