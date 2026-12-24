"""Test only: one row of a record type's table, made from its columns (F0.3 route tests): every required column a plain
value of its type (a checked one: the first value its CHECK allows), a foreign key the smallest id of the table it
names (made first when that one is empty)."""
from __future__ import annotations

import datetime as dt
import re
import decimal
import uuid

import sqlalchemy as sa


def _value(col, ids):
    for fk in col.foreign_keys:
        return ids(fk.column.table, fk.column)
    for ck in col.table.constraints:  # "col IN ('A', 'B')": the first allowed value
        m = isinstance(ck, sa.CheckConstraint) and re.search(rf"\b{col.name} IN \('([^']*)'", str(ck.sqltext))
        if m:
            return m.group(1)
    t = col.type
    py = None
    try:
        py = t.python_type
    except NotImplementedError:
        pass
    if isinstance(t, sa.Enum):
        return t.enums[0]
    if py is bool:
        return False
    if py is int:
        return 1
    if py in (float, decimal.Decimal):
        return 0
    if py is dt.datetime:
        return dt.datetime.now(dt.UTC)
    if py is dt.date:
        return dt.date.today()
    if py is uuid.UUID:
        return uuid.uuid4()
    if py in (dict, list):
        return {}
    if py is str:
        n = getattr(t, "length", None) or 8
        return ("x" + uuid.uuid4().hex)[: max(1, min(n, 12))]
    return None


async def one_row(conn, table: sa.Table, **given) -> int:
    """The id of a new row of `table` (its required columns filled; `given` wins)."""
    async def ids(t, c):
        got = (await conn.execute(sa.select(sa.func.min(c)))).scalar_one()
        return got if got is not None else await one_row(conn, t) if c.name == "id" else None
    row = {}
    for col in table.columns:
        if col.name in given:
            row[col.name] = given[col.name]
        elif col.primary_key or col.nullable or col.server_default is not None or col.default is not None or col.computed:
            continue
        else:
            v = _value(col, ids)
            row[col.name] = await v if hasattr(v, "__await__") else v
    return (await conn.execute(sa.insert(table).values(**row).returning(table.c.id))).scalar_one()
