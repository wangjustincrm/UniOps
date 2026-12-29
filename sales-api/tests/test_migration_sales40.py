"""sales40_amazon_channel: the new values and columns, down and up again; the downgrade refuses while Amazon rows
exist (changing nothing). Ends at head."""
import pytest
import sqlalchemy as sa

from tests.conftest import SYNC_URL, run_alembic

COLUMNS = {("sales_orders", "fulfilled_by"), ("sales_item_partner_codes", "unit"), ("sales_gateway_transactions", "order_id")}


def _has(eng, table: str, column: str) -> bool:
    return column in {c["name"] for c in sa.inspect(eng).get_columns(table)}


def test_sales40_adds_the_columns_and_goes_back(migrated_db):  # noqa: ARG001
    eng = sa.create_engine(SYNC_URL, poolclass=sa.pool.NullPool)
    try:
        assert all(_has(eng, t, c) for t, c in COLUMNS)
        run_alembic("downgrade", "sales39_table_settings", check=True)
        assert not any(_has(eng, t, c) for t, c in COLUMNS)
        names = {c["name"] for c in sa.inspect(eng).get_check_constraints("sales_connections")}
        assert "ck_sales_connections_partner_shopify_only" in names
        run_alembic("upgrade", "head", check=True)
        assert all(_has(eng, t, c) for t, c in COLUMNS)
        names = {c["name"] for c in sa.inspect(eng).get_check_constraints("sales_connections")}
        assert "ck_sales_connections_partner_store_only" in names
    finally:
        run_alembic("upgrade", "head", check=True)
        eng.dispose()


@pytest.mark.parametrize("insert, cleanup", [
    ("INSERT INTO sales_partners (code, name, abbrev, channel, settlement_mode, sending_mode, delay_minutes, invoice_method,"
     " dc_routing_required, active, version, created_by_name) VALUES ('AmzMig', 'Amazon', 'AMZM', 'AMAZON', 'MARKETPLACE',"
     " 'AUTOMATIC', 0, 'NONE', false, true, 1, 'test')",
     "DELETE FROM sales_partners WHERE code = 'AmzMig'"),
    ("INSERT INTO sales_connections (name, kind, after_read, stable_seconds, can_read, can_write, schedule_minutes,"
     " active, version, created_by_name) VALUES ('amz mig', 'AMAZON_SETTLEMENT', 'LEAVE', 60, true, false, 60, true, 1, 'test')",
     "DELETE FROM sales_connections WHERE name = 'amz mig'"),
])
def test_sales40_downgrade_refuses_while_amazon_rows_exist(migrated_db, insert, cleanup):  # noqa: ARG001
    eng = sa.create_engine(SYNC_URL, poolclass=sa.pool.NullPool)
    try:
        with eng.begin() as c:
            c.execute(sa.text(insert))
            head = c.execute(sa.text("SELECT version_num FROM alembic_version_sales")).scalar()
        out = run_alembic("downgrade", "sales39_table_settings")
        assert out.returncode != 0 and "sales40 downgrade refused" in out.stdout
        assert all(_has(eng, t, c) for t, c in COLUMNS)  # nothing was changed
        with eng.connect() as c:
            # still where it was (a later revision's downgrade ran in the same transaction and was rolled back too)
            assert c.execute(sa.text("SELECT version_num FROM alembic_version_sales")).scalar() == head
    finally:
        with eng.begin() as c:
            c.execute(sa.text(cleanup))
        run_alembic("upgrade", "head", check=True)
        eng.dispose()
