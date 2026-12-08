"""The mandatory evidence trigger (CORE_DESIGN §4.3): UPDATE refused; DELETE and TRUNCATE refused unless
``SET LOCAL platform.purge = 'on'`` (set only by the retention job or a dedicated purge role).

Triggers cannot stop DDL: DROP/DETACH PARTITION, ALTER TABLE ... DISABLE TRIGGER and DROP TRIGGER are closed by
the database role instead. The application role must not own the evidence tables and must not hold TRUNCATE
(see M0_NOTES.md, "Database role")."""

from __future__ import annotations

SCHEMA = "platform"  # every evidence object lives in schema `platform` (DSC §1.15)
FUNCTION = f"{SCHEMA}.evidence_guard"

CREATE_FUNCTION = f"""
CREATE OR REPLACE FUNCTION {FUNCTION}() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'UPDATE' THEN
        RAISE EXCEPTION 'evidence.append_only: % is append-only', TG_TABLE_NAME USING ERRCODE = 'P0001';
    END IF;
    IF TG_OP IN ('DELETE', 'TRUNCATE') AND coalesce(current_setting('platform.purge', true), '') <> 'on' THEN
        RAISE EXCEPTION 'evidence.purge_flag_required: % on % needs platform.purge', TG_OP, TG_TABLE_NAME
            USING ERRCODE = 'P0001';
    END IF;
    IF TG_OP = 'TRUNCATE' THEN
        RETURN NULL;
    END IF;
    RETURN OLD;
END
$$;
"""

DROP_FUNCTION = f"DROP FUNCTION IF EXISTS {FUNCTION}()"


def qualified(table: str) -> str:
    return f"{SCHEMA}.{table}"


def trigger_name(table: str) -> str:
    return f"{table}_append_only"


def create_trigger(table: str) -> str:
    """A row trigger on the partitioned parent; PostgreSQL clones it onto every partition."""
    return (f"CREATE TRIGGER {trigger_name(table)} BEFORE UPDATE OR DELETE ON {qualified(table)} "
            f"FOR EACH ROW EXECUTE FUNCTION {FUNCTION}()")


def drop_trigger(table: str) -> str:
    return f"DROP TRIGGER IF EXISTS {trigger_name(table)} ON {qualified(table)}"


TRIGGER_EXISTS = """
SELECT count(*) FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE n.nspname = 'platform' AND c.relname = :table AND t.tgname = :name AND NOT t.tgisinternal
"""


def truncate_trigger_name(table: str) -> str:
    return f"{table}_no_truncate"


def create_truncate_trigger(table: str) -> str:
    """Statement-level TRUNCATE guard; created on the parent and on every partition (TRUNCATE of a partition
    does not fire the parent's statement trigger)."""
    return (f"CREATE OR REPLACE TRIGGER {truncate_trigger_name(table)} BEFORE TRUNCATE ON {qualified(table)} "
            f"FOR EACH STATEMENT EXECUTE FUNCTION {FUNCTION}()")
