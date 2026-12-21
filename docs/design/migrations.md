# Migrations: one Alembic chain per table owner (phase-2 plan gap 1)

Decided (phase-2 plan Q2, recommended answer, taken by the controller on 2026-12-18; the user may overrule it):
Alembic, one chain for the base and one per module, each with its own version table; the first revision adopts the
tables a database already has.

## 1. Chains

| Chain | Tables | Version table | Where it runs |
|---|---|---|---|
| `base` (`uniops_base/identity/migrations`) | `identity_*` except the provider's (19) | `alembic_version_base` | every application on the base |
| `provider` (`uniops_base/identity/provider/migrations`) | `identity_provider_*`, `identity_credentials` (14, `provider/models.py`) | `alembic_version_provider` | only where the provider is hosted (`with_provider` adds it) |
| a module's own (the demo: `demo_app/migrations`) | its prefixes (the demo: `demo_`, `contact`) | `alembic_version_<name>` | after the base's and the provider's |

- A `Chain` (`uniops_base/migrations/chain.py`) names its tables by prefix (and the prefixes it leaves to another
  chain), so autogenerate and `alembic check` see its own tables, an unknown table under its prefix too, and never
  another owner's. A test pins that every identity table is in exactly one chain and that the provider's chain is
  exactly `provider/models.py`.
- One Alembic environment (`uniops_base/migrations/env.py`) serves every chain; the runner passes the chain and the
  connection in. Synchronous psycopg2; an asyncpg URL is turned into a psycopg2 one.
- CLI: `python -m uniops_base.migrations upgrade|check|current|revision|downgrade package.module:CHAINS`, the URL from
  an environment variable (`--url-env`, default `DATABASE_URL`), never argv. Revision ids are at most 32 characters.
- A downgrade that drops tables refuses, changing nothing, while any of them holds a row (`ops.refuse_if_rows`).

## 2. The runner (`uniops_base/migrations/runner.py`)

Each chain in order, under a PostgreSQL advisory lock of its own (`pg_advisory_lock(LOCK_CLASS, crc32(name))`): two
runners at once give one adopt (or upgrade), and the second waits, then finds the head and does nothing.

- version table present, or no tables yet: `upgrade head`;
- tables present but no version table (made by `create_all` before the chains): **adopt**. The chain's `before_adopt`
  runs first (the application's frozen catch-up list: the demo's old `UPGRADE`, split per chain), then the live tables
  are compared with what the first revision makes in a scratch schema that is rolled back: columns (sorted by name:
  a column added later comes last), types, nullability, defaults, primary key, foreign keys, indexes, unique and check
  constraints, triggers. Equal: stamp the first revision, then `upgrade head`. Any difference: refused, each named, and
  nothing changed (one transaction, the catch-up statements included).

So the first revision is frozen: a change of the tables is a revision after it (`base02_transition_rules` is the first).
Tables a **later** `create_all` made (the models of today) are not what the first revision makes, and are refused.

The demo: `dev.sh up` → `python -m demo_app.seed` → `seed.create_tables` → `runner.migrate(base, provider, demo)`. The
seed's guard (a database ending in `_demo` or `_test`) stays the demo's, before the runner is called.

## 3. Start-up

`BaseApp` checks, before the first request: every module's tables have their columns (`schema_check.check`; a
module with chains is checked by its chains' tables, so the provider's tables are checked only where its chain is
mounted), and each chain's version table is at the code's head (`schema_check.check_heads`). Behind, or at a
revision the code does not know (migrated by newer code), refuses to start; so does a chain with no version table
("its migrations never ran"), while `schema_check.REQUIRE_VERSIONS` is on (the default). The base's own tests, which
make their tables with `create_all`, turn it off in their conftest; such a chain is then checked by its columns only.

## 4. The mixin rule

When a base mixin's columns change (`Audited`, `Versioned`, the audit-log, security-log, views or table-settings
mixins…), the base ships an op helper in `uniops_base/migrations/ops.py` that makes the change on one table, and each
module that uses the mixin adds a one-line revision to **its own** chain calling it for its tables. The base never
alters a module's tables from the base's chain. This is also how a module that adopts the base later takes the base's
mixin changes: its audit tables live in its own chain.

## 5. Limits

- The adopt compares the schema, not the data: rows are kept as they are.
- Offline (SQL script) mode is not supported.
- A superuser can still change a table behind the chain's back; `alembic check` and the start-up column check catch a
  missing column, not every difference.
