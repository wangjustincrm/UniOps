"""`resource_router` (design §13.5; user 2026-11-24): the whole HTTP surface of one list, from what its service
declares (platform/resource.py).

    router = resource_router(PartnerService, uow=get_uow)

list · meta · suggest · export.csv · actions · history · files · get, and for a CrudService create · update (`?version=`) · deactivate ·
import.csv (`?dry_run=`). Deactivate is mounted only for a Deactivatable model, and the CSV import only for a service
that declares its CSV columns and key: a route that can only fail is never offered. The router enforces no permission
of its own: the service checks the keys it declares (app/platform/authorization.py), so the same rule holds for any
other caller. `uow` is the business code's request-scoped unit of work (it authenticates the caller). Each write
commits by itself, once, when its endpoint returned (platform/routes.py).
"""
# No `from __future__ import annotations`: FastAPI must see the real types of
# the closures' parameters (the service's schemas and the dependencies).
import dataclasses
from collections.abc import Callable
from typing import Annotated, Any

from fastapi import APIRouter, Depends, File, Query, Request, Response, UploadFile
from pydantic import BaseModel, Field
from starlette.exceptions import HTTPException

from uniops_base.audit import AuditEntryRead
from uniops_base.auditing.decorators import audited
from uniops_base.bulk_actions import action_router
from uniops_base.entities import Deactivatable
from uniops_base.errors import InvalidInput
from uniops_base.files import FileResult, read_upload
from uniops_base.record_files.service import NOTE_PART_MAX, counted, too_large
from uniops_base.query import Page, QuerySpec, export_columns, query_spec
from uniops_base.resource import RecordFile
from uniops_base.services import MAX_IMPORT_BYTES, CrudService, ReadOnlyService
from uniops_base.routes import Router, own_commit
from uniops_base.sensitive import sensitive_of


def page_body(page: Page) -> dict:
    """A list response: `{items, total}`, plus `groups` and `groups_truncated`
    when the query grouped (design §13.19), and `totals` when the resource sums fields."""
    body: dict = {"items": [i.model_dump(mode="json") for i in page.items], "total": page.total}
    if page.groups is not None:
        body["groups"] = [g.model_dump(mode="json") for g in page.groups]
        body["groups_truncated"] = page.groups_truncated
    if page.totals is not None:
        body["totals"] = [t.model_dump(mode="json") for t in page.totals]
    return body


def resource_router(
    service_cls: type[ReadOnlyService],
    *,
    uow: Callable[..., Any],
    custom: APIRouter | None = None,
    runtime: Callable[..., Any] | None = None,
) -> APIRouter:
    """Every route the service's `resource` declares (platform/resource.py), and for a CrudService its writes. The
    fixed paths come first, then `custom` (the list's hand-written routes, on a router of the same prefix), and
    /{id} last: a fixed path is never taken for an id. The service checks its permissions."""
    res = service_cls.resolved()
    if not res.path:
        raise TypeError(f"{service_cls.__name__} declares no resource path")
    r = Router(prefix=res.path, tags=list(res.tags) or [res.path.strip("/")])
    Read = service_cls.read_schema
    UoW = Annotated[Any, Depends(uow)]
    Spec = Annotated[QuerySpec, Depends(query_spec)]

    @r.get("")
    async def list_(u: UoW, spec: Spec) -> dict:
        return page_body(await service_cls(u).list(spec))

    @r.get("/count")
    async def count(u: UoW, spec: Spec) -> dict:
        """The list's count alone, for the same query (#32: the search panel's "Search (42)")."""
        return {"total": await service_cls(u).count(spec)}

    @r.get("/meta")
    async def meta(u: UoW) -> dict:
        return await service_cls(u).meta()

    if res.suggest:
        @r.get("/suggest")
        async def suggest(u: UoW, field: str, q: str = "") -> list[str]:
            return await service_cls(u).suggest(field, q[:100])

    if res.export:
        _export_route(r, service_cls, UoW, Spec)
    crud = issubclass(service_cls, CrudService)
    if crud and service_cls.csv_columns and service_cls.csv_key:
        _import_route(r, service_cls, UoW)
    if (registry := res.action_registry()) is not None:
        r.include_router(action_router(registry, uow, runtime))
    if res.workflow is not None:
        @r.get("/transitions")
        async def transitions(u: UoW, ids: Annotated[str, Query(max_length=2000)]) -> dict:
            """For a page of rows (?ids=1,2,3, at most 100): each one's open transitions {id, label, allowed, why_not},
            in one query; a row this person may not see is left out."""
            return await service_cls(u).transitions(ids)
    if sensitive_of(service_cls.repo_cls.model):
        @r.post("/{id}/reveal")  # a POST: it writes an audit row, so no prefetch, cache or cross-site GET may run it
        @audited  # who revealed which field of which record: always kept (never the value)
        async def reveal(u: UoW, id: int, field: Annotated[str, Query(max_length=80)]) -> dict:
            return await service_cls(u).reveal(id, field)

    if res.history:
        @r.get("/{id}/audit", response_model=list[AuditEntryRead])
        async def history(u: UoW, id: int):
            return await service_cls(u).history(id)

    for f in res.files:
        _file_route(r, service_cls, f, UoW, Spec)
    if res.print is not None:
        _print_route(r, service_cls, UoW)
    if res.attachments is not None:
        _record_files_routes(r, service_cls, UoW)

    if custom is not None:
        if custom.prefix != r.prefix:
            raise ValueError(f"the custom routes of {res.path} are under {custom.prefix!r}")
        r.routes.extend(custom.routes)

    if res.get and res.detail is not None:
        @r.get("/{id}", response_model=res.detail)
        async def detail(u: UoW, id: int):
            return await service_cls(u).detail(id)  # type: ignore[attr-defined]
    elif res.get:
        @r.get("/{id}", response_model=Read)
        async def get(u: UoW, id: int):
            return await service_cls(u).get(id)
    if crud:
        _write_routes(r, service_cls, UoW)
    return r


def _write_routes(r: APIRouter, service_cls: type[CrudService], UoW: Any) -> None:
    Read, Create, Update = service_cls.read_schema, service_cls.create_schema, service_cls.update_schema

    @r.post("", response_model=Read, status_code=201)
    async def create(u: UoW, data: Create):  # type: ignore[valid-type]
        return await service_cls(u).create(data)

    @r.put("/{id}", response_model=Read)
    async def update_(u: UoW, id: int, data: Update, version: Annotated[int | None, Query()] = None):  # type: ignore[valid-type]
        return await service_cls(u).update(id, data, version)

    @r.get("/{id}/allowed")
    async def allowed(u: UoW, id: int) -> dict:
        """What the person may do to this record now: write, remove (UX round 2 H3)."""
        return await service_cls(u).allowed(id)

    if issubclass(service_cls.repo_cls.model, Deactivatable):
        @r.post("/{id}/deactivate", response_model=Read)
        async def deactivate(u: UoW, id: int):
            return await service_cls(u).deactivate(id)


def _export_route(r: APIRouter, service_cls: type[ReadOnlyService], UoW: Any, Spec: Any) -> None:
    async def export(u: UoW, spec: Spec, columns: Annotated[list[str] | None, Depends(export_columns)] = None) -> Response:
        data = await service_cls(u).export_csv(spec, columns)
        return FileResult(data, service_cls.resolved().file_name, media_type="text/csv")

    # Resource.export_audited: who took which rows, always kept (a GET is not saved otherwise)
    r.get("/export.csv")(audited(export) if service_cls.resolved().export_audited else export)


def _file_route(r: APIRouter, service_cls: type[ReadOnlyService], f: RecordFile, UoW: Any, Spec: Any) -> None:
    def answer(made: tuple[str, bytes]) -> Response:
        return FileResult(made[1], made[0], media_type=f.media_type, inline=f.inline)

    if f.over == "list":
        @r.get(f"/{f.path}")
        async def list_file(u: UoW, spec: Spec) -> Response:
            return answer(await getattr(service_cls(u), f.method)(spec))
    else:
        async def record_file(u: UoW, id: int) -> Response:
            return answer(await getattr(service_cls(u), f.method)(id))
        r.get(f"/{{id}}/{f.path}")(audited(record_file) if f.audited else record_file)


def _print_route(r: APIRouter, service_cls: type[ReadOnlyService], UoW: Any) -> None:
    """"Print / PDF" (documents/printing.py, docs/design/record-pdf.md §12.6): always an attachment with the download
    headers (the page shows it from a blob), always in the audit log. A POST: it writes the record's History line, so a
    signed-in browser sends it only with the session's CSRF token (a link or a top-level navigation from another site
    cannot plant "Printed by" lines); committed as any write, once, after the endpoint."""
    from uniops_base.documents.printing import PRINT_PATH

    @r.post(f"/{{id}}/{PRINT_PATH}")
    @audited  # who printed which record, when: always kept (never a value)
    async def print_record(u: UoW, id: int) -> Response:
        name, data, media_type = await service_cls(u).print_record(id)
        return FileResult(data, name, media_type=media_type, inline=False)


def _record_files_routes(r: APIRouter, service_cls: type[ReadOnlyService], UoW: Any) -> None:
    """A person's files on the record (record_files/, docs/design/record-files.md §5): list, upload, download,
    replace, remove. An upload's body is bounded before it is parsed (§6.1, §12.2): a Content-Length past the bound is
    answered 413 at once, and a body without one is counted as it arrives."""

    async def form_of(request: Request, files: Any, id: int) -> Any:
        caps = files.decl.caps()
        length = request.headers.get("content-length")
        if length is not None and (not length.isdigit() or int(length) > caps.body):
            raise too_large(caps.file)
        await files.check_write(id)  # before a byte is parsed: who may not change the record sends nothing
        body = Request(request.scope, receive=counted(request.receive, caps.body, caps.file))
        try:
            form = await body.form(max_files=1, max_fields=3)
        except HTTPException as e:  # the parser's own refusal (a part too large, too many parts, not multipart)
            raise InvalidInput("record_file.form", "Send one file, with a note at most.", {"detail": e.detail}) from None
        upload = form.get("file")
        if upload is None or isinstance(upload, str):
            raise InvalidInput("record_file.form", "Choose a file to attach.", {"field": "file"})
        texts = {k: (v if isinstance(v, str) else None) for k, v in form.items() if k != "file"}
        if any(v is not None and len(v.encode()) > NOTE_PART_MAX for v in texts.values()):
            await form.close()
            raise InvalidInput("record_file.form", "A note or a reason may be at most 2 KB.", {"max_bytes": NOTE_PART_MAX})
        return form, upload, texts

    @r.get("/{id}/files")
    async def record_files(u: UoW, id: int) -> list[dict]:
        return await service_cls(u).files_of().list(id)

    @r.post("/{id}/files", status_code=201)
    async def attach(u: UoW, id: int, request: Request) -> dict:
        files = service_cls(u).files_of()
        form, upload, texts = await form_of(request, files, id)
        try:
            return await files.upload(id, upload, texts.get("note"))
        finally:
            await form.close()

    @r.get("/{id}/files/{fid}/content")
    @audited  # who took which file of which record, when: always kept, as a reveal
    async def record_file_content(u: UoW, id: int, fid: int) -> Response:
        name, data = await service_cls(u).files_of().content(id, fid)
        return FileResult(data, name, media_type="application/octet-stream")

    @r.post("/{id}/files/{fid}/replace")
    async def replace_file(u: UoW, id: int, fid: int, request: Request) -> dict:
        files = service_cls(u).files_of()
        form, upload, texts = await form_of(request, files, id)
        try:
            return await files.replace(id, fid, upload, texts.get("note"), texts.get("reason"))
        finally:
            await form.close()

    class RemoveBody(BaseModel):
        reason: str = Field(default="", max_length=2000)

    @r.post("/{id}/files/{fid}/remove")
    async def remove_file(u: UoW, id: int, fid: int, body: RemoveBody) -> dict:
        return await service_cls(u).files_of().remove(id, fid, body.reason)


def _import_route(r: APIRouter, service_cls: type[CrudService], UoW: Any) -> None:
    @r.post("/import.csv")
    @own_commit("a dry run and a refused file keep nothing")
    async def import_(u: UoW, file: Annotated[UploadFile, File()], dry_run: bool = True) -> dict:
        # Read one byte past the limit: the service refuses an oversized file
        # without the whole upload ever being held in memory.
        report = await service_cls(u).import_csv(await read_upload(file, MAX_IMPORT_BYTES), dry_run=dry_run)
        if report.ok and not dry_run:
            await u.commit()
        body = dataclasses.asdict(report)
        body["counts"] = report.counts
        return body
