"""What may be asked about, and an answer's query as a workbook: epms-api's
/assistant/schema, /assistant/query and /assistant/export, with the data from the
services. Both gates (permission, row scope) are the services' own, under the caller's
token."""
from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel, Field

from app.core.deps import BearerToken, CurrentUserPayload
from app.core.ontology import REGISTRY, get_entity
from app.services import assistant_export, assistant_port

router = APIRouter(prefix="/assistant", tags=["assistant"])


class WhereClause(BaseModel):
    field: str
    op: str = "eq"
    value: object | None = None


class Period(BaseModel):
    field: str | None = None
    # A named calendar period, resolved server-side (controlled_query.
    # calendar_range); shift_years moves it, -1 = same period last year.
    calendar: str | None = None
    shift_years: int | None = None
    last_n_months: int | None = None
    last_n_days: int | None = None
    # `from` is a Python keyword, so the wire name is set via alias.
    from_: str | None = Field(default=None, alias="from")
    to: str | None = None

    model_config = {"populate_by_name": True}


class OrderBy(BaseModel):
    field: str
    desc: bool = False


class QueryRequest(BaseModel):
    entity: str
    # Only used by /export, to head the sheet with what was asked.
    question: str | None = None
    select: list[str] | None = None
    where: list[WhereClause] | None = None
    group_by: list[str] | None = None
    metrics: list[str] | None = None
    period: Period | None = None
    order_by: OrderBy | None = None
    limit: int | None = None


async def _asked(run, request: dict) -> dict:
    try:
        return await run(request)
    except assistant_port.QueryRejected as exc:
        # 422 with the reason intact, as everywhere a query is refused.
        raise HTTPException(status_code=422, detail=str(exc))
    except assistant_port.QueryTimedOut:
        raise HTTPException(status_code=504, detail="query timed out")


@router.get("/schema")
async def assistant_schema(user: CurrentUserPayload, token: BearerToken, app: str | None = None):
    """The queryable entities this caller may actually reach, for the panel's opening
    line. `app` leaves out what that app's assistant does not use (ISS-0015)."""
    return await assistant_port.of(None, user=user, token=token).ask("schema", app=app)


@router.post("/query")
async def assistant_query(body: QueryRequest, user: CurrentUserPayload, token: BearerToken):
    port = assistant_port.of(None, user=user, token=token)
    return await _asked(port.query, body.model_dump(by_alias=True, exclude_none=True, exclude={"question"}))


def _column_headings(entity, labels: list[str]) -> dict[str, str]:
    """Field key -> the label a person would recognise, following links.

    A heading of "order.originating_pr.department_name" is accurate and
    unreadable; the ontology already carries a human label for every field, and
    for a hop the useful heading names both ends.
    """
    out: dict[str, str] = {}
    for key in labels:
        parts = key.split(".")
        current = entity
        try:
            for step in parts[:-1]:
                current = REGISTRY[current.links[step].target]
            field = current.fields.get(parts[-1])
        except (KeyError, AttributeError):
            field = None
        if field is None:
            # A metric, or something the registry does not describe. The key
            # itself beats a wrong guess.
            metric = entity.metrics.get(key)
            out[key] = metric.label if metric else key
            continue
        out[key] = field.label if current is entity else f"{current.label.split('—')[0].strip()}: {field.label}"
    return out


@router.post("/export")
async def assistant_export_xlsx(body: QueryRequest, user: CurrentUserPayload, token: BearerToken) -> Response:
    """Run a query again, in full, and return it as a workbook — re-run under THIS
    caller's scope, not that of whoever produced the answer. Not a tool the model can
    call: the person saw the answer and asked for it as a file."""
    entity = get_entity(body.entity)
    if entity is None:
        raise HTTPException(status_code=422, detail=f"Unknown entity '{body.entity}'")
    request = body.model_dump(by_alias=True, exclude_none=True, exclude={"question"})
    result = await _asked(assistant_port.of(None, user=user, token=token).export, request)
    if result.get("denied"):
        raise HTTPException(
            status_code=403,
            detail="You do not have permission to view that kind of document.")

    labels = result.get("labels") or []
    content = assistant_export.build_workbook(
        question=body.question or "",
        entity_label=entity.label.split("—")[0].strip(),
        query=request,
        rows=result["rows"],
        labels=labels,
        headers=_column_headings(entity, labels),
        totals=result.get("totals"),
        currency_split=result.get("currency_split"),
        truncated=result.get("truncated", False),
        row_cap=result.get("row_cap", 0),
        generated_for=user.get("email") or None,
    )
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition":
                f'attachment; filename="{assistant_export.filename_for(entity.name)}"',
            # Without this a cross-origin download cannot read the name above.
            "Access-Control-Expose-Headers": "Content-Disposition",
        },
    )
