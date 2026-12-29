# Sales on base: the migration chains

Status: plan, accepted 2026-12-29. Nothing has been built and no migration has been run.

## Decision

Base's identity migrations do not join Sales' Alembic chain. They stay their own chain, with their own version table,
and run before Sales' chain. They are not copied into `sales-api/alembic`, and there is no branch label or
`depends_on`.

## Why

- **The shared database already works this way.** Each owner has its own version table: Sales uses
  `alembic_version_sales` (its env filters to `sales_*`), and identity-api uses `alembic_version_identity`. Base does
  the same. `uniops_base.migrations.Chain` gives each chain `alembic_version_<name>`, a prefix filter and its own lock.
- **Copying would fork the revision files.** base01–base05 would drift from the package, which is the same drift
  `app/platform` had. Every base change would also need a merge revision in Sales.
- **A branch label puts both lines in one version table with two heads.** `alembic upgrade head` then fails, and
  every deploy must say `heads`. That is the multi-head state Sales already had trouble with.

The past head trouble came from identity-api, not sales-api. `0023_freight_perms` and `0023_sales_perms` both branched
from `0022` and needed `0024_merge_sales_freight`. Then `0024_employee_perms` needed `0026_merge_sales_hr`. The cause
was permissions and roles written as migrations on parallel branches; `0027`–`0031` are all Sales roles and keys. In
base, permission keys are declared in code and roles are data, applied through the starting sets. Adopting base
removes that kind of migration.

## The chains

| Chain | Version table | Tables | Runs where |
|---|---|---|---|
| `base` (`uniops_base.identity.migrations`) | `alembic_version_base` | `identity_*`, except the provider's | every module on base, Sales included |
| `provider` | `alembic_version_provider` | `identity_provider_*`, `identity_credentials` | only where the provider is hosted. Sales is a client and does not run it |
| Sales (`sales-api/alembic`) | `alembic_version_sales` | `sales_*` | Sales, unchanged: `sales41` and later continue there |

**No table names collide.** Checked on dev/amir with git grep:

- No service has a table named `identity_*`, and nothing references `alembic_version_base`.
- identity-api's tables have no prefix: `users`, `role_defs`, `role_permissions`, `role_permission_locks`,
  `user_roles`, `permission_defs`, `sod_rules`, `company_config` and `audit_log`.
- Base's other building blocks are tables the module owns under its own prefix: audit, views, table settings, files,
  tasks, runs and settings. For Sales these stay its existing `sales_*` tables.

## Order at the Sales cut-over

1. Back up the database and get the user's OK first. This adds tables to the shared production database.
2. Run `python -m uniops_base.migrations` from Sales' image, with the base chain only and no provider. Run it before
   Sales' own `alembic upgrade head`. On a database with neither `alembic_version_base` nor any `identity_*` table, the
   runner takes the plain upgrade path, not adopt.
3. Then Sales' own chain, unchanged.
4. The start-up schema check covers the base chain's tables and Sales' own.

Later, and not needed for v1: Sales' Alembic can become a `Chain`, so that one runner does both under the locks.

Every new base revision checks `alembic heads` first, and its revision id is at most 32 characters.

## Not decided here: the data

After step 2, `identity_*` is empty. Sales' users, roles and grants live in identity-api's tables, which Sales reads
through `packages/authz`. Both plans choose a one-time copy or sync from identity-api into `identity_*` at the Sales
cut-over. It is a script, not a migration, run with the user present after a dry-run diff. identity-api stays the
source until the cut-over. That is the user's decision, and nothing on the data side is built until they decide.

## To build later

The migration side is small:

- the deploy step;
- one test showing that the base and Sales chains both reach head on one database, with two version tables.

The data side is medium, and waits for the user.
