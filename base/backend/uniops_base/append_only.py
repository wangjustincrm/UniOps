"""Append-only tables at the database level (audit-log note §3.2): UPDATE, DELETE and
TRUNCATE on the named tables raise, unless the transaction first called `<prefix>_break_glass(reason, who)`, which
writes a request-log row (kind `cli`) saying who and why. Only a trigger stops a bug or a script that "fixes" history:
the app's own database role may write these tables. Limit: a superuser can still drop a trigger.

A module calls `install` from its migration (the demo: after create_all). Names are per module (the prefix), so two
modules in one database do not collide.
"""
from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any

from sqlalchemy import text

_NAME = re.compile(r"^[a-z][a-z0-9_]{0,40}$")


def _check(*names: str) -> None:
    for n in names:
        if not _NAME.match(n):
            raise ValueError(f"append_only: {n!r} is not a plain table or prefix name")


def statements(prefix: str, tables: Iterable[str], log_table: str) -> list[str]:
    tables = list(tables)
    _check(prefix, log_table, *tables)
    setting = f"{prefix}.break_glass"
    out = [
        f"""CREATE OR REPLACE FUNCTION {prefix}_refuse_change() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF coalesce(current_setting('{setting}', true), '') = '' THEN
                RAISE EXCEPTION '% on % is refused: the table is append-only ({prefix}_break_glass(reason, who) first)',
                    TG_OP, TG_TABLE_NAME USING ERRCODE = 'insufficient_privilege';
            END IF;
            RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
        END $$""",
        f"""CREATE OR REPLACE FUNCTION {prefix}_break_glass(reason text, who text) RETURNS void LANGUAGE plpgsql AS $$
        BEGIN
            IF coalesce(trim(reason), '') = '' OR coalesce(trim(who), '') = '' THEN
                RAISE EXCEPTION 'break-glass needs a reason and who';
            END IF;
            PERFORM set_config('{setting}', reason, true);  -- this transaction only
            INSERT INTO {log_table} (id, kind, name, correlation_id, user_name, execution_time, entity_changes, extra)
            VALUES (gen_random_uuid(), 'cli', 'break-glass', 'break-glass', who, now(), 0,
                    jsonb_build_object('reason', reason, 'tables', '{", ".join(tables)}'));
        END $$""",
    ]
    for t in tables:
        out.append(f"DROP TRIGGER IF EXISTS trg_{t}_append_only ON {t}")
        out.append(f"CREATE TRIGGER trg_{t}_append_only BEFORE UPDATE OR DELETE ON {t} "
                   f"FOR EACH ROW EXECUTE FUNCTION {prefix}_refuse_change()")
        out.append(f"DROP TRIGGER IF EXISTS trg_{t}_no_truncate ON {t}")
        out.append(f"CREATE TRIGGER trg_{t}_no_truncate BEFORE TRUNCATE ON {t} "
                   f"FOR EACH STATEMENT EXECUTE FUNCTION {prefix}_refuse_change()")
    return out


async def install(conn: Any, prefix: str, tables: Iterable[str], log_table: str) -> None:
    """On an async connection in a transaction (`engine.begin()`): the functions and the triggers (idempotent)."""
    for s in statements(prefix, tables, log_table):
        await conn.execute(text(s))
