"""sales41_item_kind_brand: two item columns, every existing item a PRODUCT with no brand; down and up again."""
import sqlalchemy as sa

from tests.conftest import SYNC_URL, run_alembic


def test_sales41_adds_kind_and_brand_keeps_items_and_goes_back(migrated_db):  # noqa: ARG001
    eng = sa.create_engine(SYNC_URL, poolclass=sa.pool.NullPool)
    cols = lambda: {c["name"] for c in sa.inspect(eng).get_columns("sales_items")}  # noqa: E731
    try:
        with eng.begin() as c:
            c.execute(sa.text("TRUNCATE sales_items RESTART IDENTITY CASCADE"))
        run_alembic("downgrade", "sales40_amazon_channel", check=True)
        assert not {"kind", "brand"} & cols()
        with eng.begin() as c:
            c.execute(sa.text("INSERT INTO sales_items (item_code, warehouse_held, version, active, created_at, created_by_name) "
                              "VALUES ('OLD1', true, 1, true, now(), 'test')"))
        run_alembic("upgrade", "head", check=True)
        assert {"kind", "brand"} <= cols()
        with eng.begin() as c:
            assert c.execute(sa.text("SELECT kind, brand FROM sales_items WHERE item_code = 'OLD1'")).one() == ("PRODUCT", None)
            try:
                with c.begin_nested():
                    c.execute(sa.text("UPDATE sales_items SET kind = 'GIFT'"))
                raise AssertionError("the check let GIFT in")
            except sa.exc.IntegrityError:
                pass
            c.execute(sa.text("UPDATE sales_items SET kind = 'MARKETING', brand = 'NIURISS'"))
    finally:
        with eng.begin() as c:
            c.execute(sa.text("TRUNCATE sales_items RESTART IDENTITY CASCADE"))
        run_alembic("upgrade", "head", check=True)
        eng.dispose()
