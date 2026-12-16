"""sales39_table_settings: a new table for the lists' table settings, down and up again. Ends at head."""
import sqlalchemy as sa

from app.models.records import TableSetting
from tests.conftest import SYNC_URL, run_alembic

TABLE = TableSetting.__tablename__


def test_sales39_adds_the_table_and_goes_back(migrated_db):  # noqa: ARG001
    eng = sa.create_engine(SYNC_URL, poolclass=sa.pool.NullPool)
    try:
        assert {c["name"] for c in sa.inspect(eng).get_columns(TABLE)} == {c.name for c in TableSetting.__table__.columns}
        run_alembic("downgrade", "sales38_partner_locations", check=True)
        assert TABLE not in sa.inspect(eng).get_table_names()
        run_alembic("upgrade", "head", check=True)
        assert TABLE in sa.inspect(eng).get_table_names()
    finally:
        run_alembic("upgrade", "head", check=True)
        eng.dispose()
