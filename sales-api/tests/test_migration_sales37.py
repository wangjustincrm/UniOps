"""sales37_customer_trees: from sales36 with orders in place, the upgrade keeps every order row and value (its four new
columns aside, all NULL), seeds Canada + its 13 provinces and the three channels with true paths, and refuses a second
root of the same key (NULLS NOT DISTINCT); the downgrade takes it all away and the upgrade comes back. Ends at head."""
import sqlalchemy as sa

from tests.conftest import SYNC_URL, run_alembic

NEW = ("customer_node_id", "place_id", "customer_id", "classified_by")


def _orders(conn) -> tuple:
    drop = "".join(f" - '{c}'" for c in NEW)
    return tuple(conn.execute(sa.text(
        f"SELECT count(*), md5(coalesce(string_agg((to_jsonb(x){drop})::text, '' ORDER BY id), '')) FROM sales_orders x")).one())


def _paths_true(conn, table: str) -> bool:
    return conn.execute(sa.text(f"""
        SELECT count(*) FROM {table} n LEFT JOIN {table} p ON p.id = n.parent_id
        WHERE n.path <> coalesce(p.path, '/') || n.id || '/' OR n.depth <> coalesce(p.depth, 0) + 1""")).scalar() == 0


def test_sales37_keeps_the_orders_seeds_the_known_parents_and_goes_back(migrated_db):  # noqa: ARG001
    run_alembic("downgrade", "sales36_audit_logs", check=True)
    eng = sa.create_engine(SYNC_URL)
    try:
        with eng.begin() as c:
            c.execute(sa.text(
                "INSERT INTO sales_orders (partner_code, source_type, source_order_id, fulfillment_status, invoice_status, "
                "first_received_at, version, created_by_name, ship_to) VALUES "
                "('M37', 'MANUAL', 'm37-1', 'Draft', 'Pending', now(), 1, 't', '{\"city\": \"Somewhere\"}')"))
            before = _orders(c)
        run_alembic("upgrade", "sales37_customer_trees", check=True)
        with eng.begin() as c:
            assert _orders(c) == before
            assert c.execute(sa.text("SELECT count(*) FROM sales_orders WHERE customer_node_id IS NOT NULL OR place_id IS NOT NULL "
                                     "OR customer_id IS NOT NULL OR classified_by IS NOT NULL")).scalar() == 0
            kinds = dict(c.execute(sa.text("SELECT kind, count(*) FROM sales_places GROUP BY kind")).all())
            assert kinds == {"country": 1, "province": 13}
            assert c.execute(sa.text("SELECT count(*) FROM sales_customer_nodes WHERE kind = 'channel'")).scalar() == 3
            assert _paths_true(c, "sales_places") and _paths_true(c, "sales_customer_nodes")
        with eng.connect() as c:  # a second root of the same key is refused (a NULL parent is not "distinct")
            try:
                with c.begin():
                    c.execute(sa.text("INSERT INTO sales_customer_nodes (path, depth, kind, name, match_key, version, "
                                      "created_by_name) VALUES ('/x/', 1, 'channel', 'Retail EDI', 'retail-edi', 1, 't')"))
                raised = False
            except sa.exc.IntegrityError:
                raised = True
            assert raised
            with c.begin():  # the admission half: another key is fine
                c.execute(sa.text("INSERT INTO sales_customer_nodes (path, depth, kind, name, match_key, version, "
                                  "created_by_name) VALUES ('/x/', 1, 'channel', 'Other', 'other', 1, 't')"))
                c.execute(sa.text("DELETE FROM sales_customer_nodes WHERE match_key = 'other'"))
        run_alembic("downgrade", "sales36_audit_logs", check=True)
        with eng.begin() as c:
            assert _orders(c) == before
            tables = set(c.execute(sa.text("SELECT tablename FROM pg_tables WHERE tablename IN "
                                           "('sales_places', 'sales_customer_nodes', 'sales_customers')")).scalars())
            assert tables == set()
            columns = set(c.execute(sa.text("SELECT column_name FROM information_schema.columns WHERE table_name = 'sales_orders'"))
                          .scalars())
            assert columns & set(NEW) == set()
    finally:
        run_alembic("upgrade", "head", check=True)
        with eng.begin() as c:
            c.execute(sa.text("DELETE FROM sales_orders WHERE partner_code = 'M37'"))
        eng.dispose()
