"""The Alembic environment of every chain (uniops_base.migrations.runner): the chain and the connection come from the
runner (`config.attributes`), so one environment serves the base's, the provider's and each module's chain. Each
chain has its own version table and sees only its own tables (Chain.include_name): autogenerate never proposes to drop
another owner's tables, and `check` still catches an unknown table under its own prefix."""
from alembic import context

config = context.config
chain = config.attributes["chain"]
connection = config.attributes["connection"]

if context.is_offline_mode():
    raise SystemExit("offline (SQL script) mode is not supported: run the chain against a database")

context.configure(connection=connection, target_metadata=chain.metadata, version_table=chain.version_table,
                  include_name=chain.include_name, include_object=chain.include_object)
with context.begin_transaction():
    context.run_migrations()
