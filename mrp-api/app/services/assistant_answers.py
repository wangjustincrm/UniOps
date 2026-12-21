"""What only mrp-api can answer for the assistant (split step 3.7, 2026-11-24).

Moved from epms-api/app/services/assistant_answers.py; plan_view.py and
producible_view.py came with them, unchanged. Both answers can be asked over HTTP
by any signed-in user (POST /assistant-data/answer/{name}), so each checks
`mrp.report.view` itself — the matrix key and nothing else: no system_admin
shortcut, and the WMS screens' inventory.view does not open recipes.
"""
from typing import Annotated

from pydantic import Field
from uniops_assistant_query.answers import Answers, Caller, Ids, Number

from app.services import plan_view, producible_view

ANSWERS = Answers()

# A material as the person wrote it: not always a code, so longer than a Number.
Material = Annotated[str, Field(max_length=200)]


@ANSWERS.serves("plan", remote=True)
async def _plan(c: Caller, material: Material | None, month: Number | None, week: Number | None):
    """The plan lines asked about, each with its derivation.

    Gated on the same permission as every other MRP entity — this reads plan
    rows, and reaching them through an explanation rather than a query does not
    make them less restricted.
    """
    if not c.may("mrp.report.view"):
        return {"denied": True}
    lines = await plan_view.find_lines(c.db, material=material, month=month, week=week)
    return {"explained": [plan_view.explain(row) for row in lines]}


@ANSWERS.serves("producible", remote=True)
async def _producible(c: Caller, product: Material, exclude: Ids):
    """How many of a product the material on hand would support.

    Gated on mrp.report.view — the same permission as every other MRP entity.
    This reads recipes and warehouse stock, and reaching them through a
    calculation rather than a query does not make them less restricted.
    """
    if not c.may("mrp.report.view"):
        return {"denied": True}
    if not product:
        return {"no_product": True}
    try:
        result = await producible_view.how_many_can_we_make(c.db, product, set(exclude))
    except producible_view.AmbiguousRecipe as exc:
        # Refused rather than resolved — see the exception's own docstring.
        return {"ambiguous": {"product": exc.product, "options": list(exc.options)}}
    return {"result": result}