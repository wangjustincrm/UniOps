"""sales38_partner_locations: DC routing gains an address and its DC number becomes optional; a route that was there stays as
it was, down and up again. Ends at head."""
import subprocess

import pytest
import sqlalchemy as sa

from app.models.config import DcRouting
from tests.conftest import SYNC_URL, run_alembic

TABLE = DcRouting.__tablename__
NEW = {"name", "address1", "address2", "city", "province", "zip", "country"}


def columns(eng):
    return {c["name"]: c["nullable"] for c in sa.inspect(eng).get_columns(TABLE)}


def test_sales38_adds_the_address_and_goes_back(migrated_db):  # noqa: ARG001
    eng = sa.create_engine(SYNC_URL, poolclass=sa.pool.NullPool)

    def run(sql):
        with eng.begin() as c:
            r = c.execute(sa.text(sql))
            return [tuple(x) for x in r] if r.returns_rows else None
    try:
        assert columns(eng) == {c.name: c.nullable for c in DcRouting.__table__.columns}
        run("DELETE FROM sales_dc_routing")  # another test's places
        run("INSERT INTO sales_partners (code, name, channel, settlement_mode, sending_mode, delay_minutes, invoice_method, "
            "dc_routing_required, version, created_by_name) VALUES ('M38', 'M38', 'TRUECOMMERCE', 'INVOICE', 'MANUAL', 0, 'NONE', true, 1, 't')")
        run("INSERT INTO sales_dc_routing (partner_code, ship_to_gln, dc_number, version, created_by_name) VALUES ('M38', '1', '6080', 1, 't')")
        run("INSERT INTO sales_dc_routing (partner_code, ship_to_gln, address1, version, created_by_name) VALUES ('M38', '2', 'x', 1, 't')")
        with pytest.raises(subprocess.CalledProcessError):  # a place without a DC number: refused, nothing lost
            run_alembic("downgrade", "sales37_customer_trees", check=True)
        assert NEW <= set(columns(eng)) and run("SELECT count(*) FROM sales_dc_routing") == [(2,)]
        run("DELETE FROM sales_dc_routing WHERE ship_to_gln = '2'")
        run_alembic("downgrade", "sales37_customer_trees", check=True)
        assert not NEW & set(columns(eng)) and columns(eng)["dc_number"] is False
        run_alembic("upgrade", "head", check=True)
        assert run("SELECT ship_to_gln, dc_number, address1, country FROM sales_dc_routing") == [("1", "6080", None, None)]
    finally:
        run("DELETE FROM sales_dc_routing WHERE partner_code = 'M38'")
        run("DELETE FROM sales_partners WHERE code = 'M38'")
        run_alembic("upgrade", "head", check=True)
        eng.dispose()
