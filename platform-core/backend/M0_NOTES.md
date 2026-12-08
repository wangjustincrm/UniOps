# M0 notes: choices and deviations

Each entry: what was chosen, why, and the design section it touches. Source of truth: `docs/platform/CORE_DESIGN.md` (v10).

## Forced by the environment or a contradiction

1. **Package `platform_core`, not `platform`** (§6, DECISIONS group 1). A top-level `platform` package shadows the standard-library `platform` module, which SQLAlchemy, pytest and Hypothesis import. The layout, ranks and guard are unchanged; only the root name differs. The existing services avoid this by nesting it (`app.platform`).
2. **Placeholders are resolved before compiling** (§4.2 `compile_criteria`, `PlaceholderDef`). `PlaceholderDef.resolve` is async, but `compile_criteria` and `admits` are sync. `await resolve_placeholders(criteria, uow, defs)` runs first, and its result is passed as the `placeholders` mapping. The design signature is kept otherwise.
3. **The open UoW is held in a contextvar, bound to its owner task** (§4.2 UnitOfWork: "never stored in a contextvar"). Without some ambient marker, a nested `factory(ctx, join=...)` cannot tell whether a UoW is open. `_open_uow` holds the owner UoW (never a bare session). It is set in `__aenter__`, which also records the owner task, and reset in `__aexit__`. A child task (`gather`/`create_task` copy the context) that asks to join gets `uow.foreign_task`; a `require_new` call in a child opens its own UoW. `spawn` runs in a fresh `Context`, so a background task never sees the open UoW (tested).
4. **A flush error inside `uow.savepoint()` does not poison the UoW** (§4.2 "after any flush exception the UoW is poisoned"; §7.2 B11 `per_record` savepoints). Otherwise a per-record savepoint could never survive a constraint violation. The savepoint rollback contains the error. Outside a savepoint, the rule holds as written: an explicit flush, an autoflush, or a refusal raised by a hook all poison the UoW.
5. **Ordering operators on text are not property-tested** (§4.2 / §4.4 "compile_criteria and admits agree"). PostgreSQL compares text with the database collation; Python compares code points. Spike 2 limits `<`, `<=`, `>`, `>=` and `between` to int, decimal, date and Money. M1 must choose one of two options: refuse ordering on TEXT fields in `Criteria`, or compile them with `COLLATE "C"`.
6. **`quantize(..., places=)`** (§4.0). The design signature `quantize(value, point, *, currency=None)` gives no scale for a non-money point. `places=` was added, and exactly one of `currency` and `places` is required.

## Smallest reasonable choices

7. **Platform tables use `PlatformBase = make_base()` in `auditing.models`** (§4.2 "one Base per application", §4.3). Alembic's target is `PlatformBase.metadata`. Module metadata joins it in M1.
8. **`Record` is the minimal L1 marker** (§4.1). `__init_subclass__` only collects the kwargs into `__record_spec__`, using the nested capability shape. It enforces `read` and requires `record_type` for module records. No validation or registration happens; that is M1 `install()`.
9. **`FieldDef` is a subset** (§4.1): no `ListUse`, `FormUse` or `fields_of` (M1). `compile_criteria` reads `model.__fields__` or a `fields=` mapping. It uses the field kinds to find MONEY fields and their `currency_field`.
10. **Hook phases are set by rank windows; at most `max_rounds` rounds of before-commit work run** (§4.1 SessionHook, §4.2): 10–40 `before_flush`, 41–59 `after_flush`, 60–70 `before_commit`, 90–99 `after_commit`. Any other rank is refused. A `before_commit` hook must declare `consumes`, because it runs only when it has pending work. `after_rollback` runs on every hook. The round loop checks for pending work before each round and refuses round `max_rounds + 1` (`uow.event_loop`).
11. **Shielded commit is `data.commit_shielded(uow)` using `asyncio.shield`** (§4.8 `owned_uow`, §7.3 spike 1). The design puts the shield in `owned_uow` (L8, M3) with `anyio.CancelScope(shield=True)`. The commit runs as an awaited inner task. A cancellation is re-raised after the commit completes. If the commit also failed, the cancellation still wins and carries the failure as its cause. The session is never used by two tasks at once.
12. **Statement-filter mechanism lives in L2** (§4.4 Statement coverage, B5b). `data.scope_statement(stmt, {table: builder})` adds the scope criterion at every SELECT level (FROM inspection through joins and aliases, subqueries, CTEs, scalar subqueries) and to UPDATE and DELETE. `refuse_raw_sql` refuses `text()`, textual selects and `literal_column()` other than `*` and `1`. Policy (which rows) stays in the filter implementation (L4). The spike's filter is a test double.
13. **Joined eager loads need `with_loader_criteria`** (§4.4). FROM inspection cannot see joins that the ORM adds at compile time (`joinedload`), so the spike filter also adds `with_loader_criteria` for ORM statements. `LoaderCriteriaOption` cannot be cloned by `cloned_traverse`, so options are set aside during the traversal and then restored.
14. **Bypass markers are unforgeable** (§4.4 Integrity reads, Statement coverage). `platform_integrity=<reason>` and `platform_unscoped=<reason>` are honoured only together with a module-private token object from `data/markers.py`. Only `IntegrityReads` sets the integrity token, and only `data.unscoped(stmt, reason)` sets the unscoped one. A bare option is refused (`data.integrity_forged`, `data.unscoped_forged`). Filters test `is_unscoped(options)`. The architecture test lists every `unscoped()` caller (`UNSCOPED_CALLERS`) and keeps the option names out of every other platform file.
15. **`IntegrityReads.execute` accepts only Insert, Update and Delete constructs without RETURNING** (§4.2). `text()` is refused because its kind cannot be verified before it runs.
16. **The time guard runs at execute time in the UoW** (§4.1 Time model: "SQL compile hook plus an ast test"). It covers every statement executed through a UoW session. Core connections outside a UoW are not covered. The ast half is a text scan of `platform_core` for `::date` and `func.date(` (in `tests/architecture`).
17. **`relationship()` defaults to `lazy="raise"` through `data.relationship`** (§4.2). SQLAlchemy has no global default. M1 install should refuse a relationship declared through the plain `sqlalchemy.orm.relationship`.
18. **`PartOf` bump** (§4.2 rank 30): the root is loaded unfiltered (an integrity-marked `session.get`) inside `before_flush`, so a root hidden from the actor is still bumped; a missing root is refused (`record.part_root_missing`). Its version is set explicitly to `old + 1`, once per flush per root. An insert, update or delete of a part each bump the root. A root that is new in the same flush is not bumped.
19. **`empty` means `IS NULL`** (§4.1, §4.4). The design does not say whether `''` counts as empty; M0 does not count it.
20. **Criteria value rules** (§4.4 NULL semantics, §1 rule 12). Operands are type-checked against the column type (MONEY from the FieldDef): INT takes int (never bool), DECIMAL takes Decimal or int, DATE takes date (not datetime), INSTANT takes an aware datetime, TEXT takes str, BOOL takes bool. A float is never accepted (`criteria.value_type`). A Decimal or Money amount with more digits than the column scale is refused (`criteria.value_scale`). Ordering operators and `between` on TEXT and BOOL are refused (`criteria.op_not_allowed`; settles note 5 for M0). `admits` validates every condition before evaluating, so it refuses exactly what `compile_criteria` refuses. Further rules: a `None` literal is refused (`criteria.null_value`; use `empty`). An empty `in` list is FALSE. An empty `not_in` list means "not NULL". A Money value on a non-MONEY field, a bare number on a MONEY field, and mixed currencies are refused. `child_of` is refused with `criteria.op_unsupported` until build step B4. Field paths with a dot are refused until P1.
21. **ConstraintCodes** (§4.2): a unique violation maps to 409 `Conflict(code)`, any other constraint to 422 `BusinessError(code)`. An unmapped constraint gives 500 `db.constraint_unmapped`, with no params; the name is logged and never returned.
22. **Error codes M0 introduces**: `uow.poisoned`, `uow.nested`, `uow.not_owner`, `uow.savepoint_outside`, `uow.foreign_task`, `data.integrity_forged`, `data.unscoped_forged`, `data.raw_connection_refused`, `data.schema_refused`, `record.part_root_missing`, `uow.closed`, `uow.commit_in_savepoint`, `uow.items_append_only`, `uow.item_not_list`, `uow.integrity_statement`, `data.text_refused`, `time.zone_invalid`, `time.nonexistent_local`, `time.zone_less_date_cast`, `record.append_only`, `record.stale_version`, `record.not_active`, `record.already_active`, `money.currency_mismatch`, `quantity.unit_mismatch`, `registry.duplicate`, `registry.frozen`, `config.*`, `context.missing`, and the `criteria.*` codes. The `en` catalog check comes with `MessageCatalog` (M2).
23. **Partitions** (§4.3): UTC month bounds, named `<table>_yYYYYmMM`. `ensure_partitions()` is idempotent (`IF NOT EXISTS`). It is called by the migration (default 3 months ahead) and by `manage.py migrate [--partitions N]`. Alembic's `include_name` skips partition tables. Identity on a partitioned parent works on PostgreSQL 15 for inserts through the parent; a direct insert into a partition would bypass it before PostgreSQL 17.
24. **Evidence triggers.** A `BEFORE UPDATE OR DELETE FOR EACH ROW` trigger sits on the partitioned parent and is cloned to every partition. A statement-level `BEFORE TRUNCATE` trigger sits on the parent and on every partition; `ensure_partitions` creates the partition triggers, because TRUNCATE of a partition does not fire the parent's trigger. DELETE and TRUNCATE pass only under `SET LOCAL platform.purge = 'on'`. Readiness fails with `evidence.partitions_low` when fewer than 2 future month partitions exist, because there is no DEFAULT partition.
25. **`manage.py` stands in for the bootstrap CLI** (§4.8, rank 8.3 in M2/M3). It sits outside the platform package. `migrate --check` refuses a database that is not empty. On an empty one it runs: upgrade; `alembic check` with `compare_server_default=True`; a CHECK-constraint name comparison against MetaData (autogenerate does not compare CHECK constraints); readiness (head, both triggers, current month plus 2 future partitions); downgrade -1; upgrade; both checks; readiness. The CHECK comparison found a real defect on its first run: the migration's `ck_*` names were run through the naming convention a second time (`ck_platform_audit_log_ck_platform_audit_log_result`). They are now wrapped in `op.f()`.
26. **Layer guard details** (§3): `platform_core/__init__.py` and `_layers.py` are unranked and must import nothing. A cycle is reported at module level, including `TYPE_CHECKING` imports. For that reason `Primitive` lives in `kernel.values` and `Definition` in `records.protocols`; `records.defs` re-exports it.
27. **Kernel details** (§4.0):
    - `SystemClock` and `FixedClock` implement `Clock`.
    - `Money` accepts an int amount and refuses float and bool.
    - `Finding.digest()` covers the code and params only.
    - `PlatformConfig` is a frozen pydantic model. `load_config()` reads the `PLATFORM_*` env vars through pydantic-settings. `identity`, `storage` and `jobs` are untyped dicts until their packages exist. `database` defaults to `SecretRef("PLATFORM_DATABASE_URL")`.
    - `spawn` and `drain` live on a `Background` instance, with a module default.
28. **Tests run only in the disposable stack** (`scripts/test.sh`): a unique `pcore-m0-*` network, `postgres:15` on tmpfs, and `python:3.12-slim` running as the invoking uid. The venv is in `.venv-docker` (git-ignored). The Hypothesis database is disabled.

29. **The UoW guards its own connection** (§4.4 Statement coverage). After a transaction begins, the UoW's connection gets a `before_execute` guard and a `before_cursor_execute` guard (the latter for `exec_driver_sql`). A statement is refused (`data.raw_connection_refused`) unless the UoW's `do_orm_execute` marked it as seen. Exceptions are the flush's own DML and SAVEPOINT bookkeeping. `await session.connection()` therefore cannot bypass the filters, the time guard or the poison check.
30. **Only `UnitOfWork.commit` commits** (§1 rule 7). A session `before_commit` listener refuses with `uow.not_owner` unless `UnitOfWork.commit` (or a savepoint release) is committing. The session's `begin_nested` is replaced on the instance so that only `uow.savepoint()` can open a SAVEPOINT (`uow.savepoint_outside`).
31. **Bulk DML on AppendOnly tables** (§4.2 AppendOnly): a bulk `delete()` is refused, and so is a bulk `update()` of any column outside `mutable`, whether ORM or Core. AppendOnly keeps a WeakSet of its mapped subclasses to recognise their tables.
32. **Statement-filter scoping, extended** (§4.4): scopes are keyed by Table object or bare name. UPDATE … FROM and DELETE … USING are narrowed on every extra table their WHERE or SET clauses read. A schema-qualified table whose bare name is not scoped is refused (`data.schema_refused`) unless its schema is explicitly allowed.
33. **Zones**: fixed-offset keys are refused (`Etc/GMT±N`, `UTC±N`, `GMT±N`, `EST`, `MST`, `HST`); plain `UTC` and `Etc/UTC` stay valid. The time guard also refuses `extract`/`date_part` of any field except epoch, and `to_char` on a timestamptz.
34. **`Finding.params` and `PlatformError.params` are read-only mappings** (MappingProxyType copies). `Finding` defines `__eq__` and `__hash__` over (code, severity, sorted params, field).

## Database role (deployment requirement, §4.3)

Triggers cannot stop DDL. DROP or DETACH PARTITION, `ALTER TABLE … DISABLE TRIGGER`, DROP TRIGGER and DROP FUNCTION are closed by the database role, not by a trigger. The application role must:

- not own the evidence tables, their partitions, or the trigger function;
- hold only INSERT and SELECT on them (TRUNCATE, UPDATE and DELETE revoked);
- not be a superuser.

Migrations, and the partition creation they run, use a separate owner role. The retention purge uses a dedicated role that may set `platform.purge`. M0 tests run as the container superuser, so the role split is not tested yet.

## Gaps M0 leaves open (for M1+)

- The database-role split above (M2 deployment and the retention job).
- Nothing in M0 checks the naive-timestamp guard against `FieldDef.kind == LOCAL_DATETIME`, because `install()` does not exist yet. The function takes an explicit allowlist.

## Stage 1, PR 2 (2026-12-08): choices and deviations

35. **Stage-1 subset of M1 §2.4–§2.5.** Built: `Entity[TKey]` and the key columns, the audited family,
    `PartitionedEntity`, generated CHECKs for keys, `*_by_kind`, deactivation and version, `code_column`,
    `text_column`, `ref_column` and `live_unique`. Not yet: `fields_of`/`FieldDef` inference, the full S1 storage
    rules per kind, `check_models` (S6), `MIXIN_SCHEMA`, `RecordSpec`/`RecordIndex`; each arrives with the stage that
    first needs it. `migrate --check` (`alembic check` plus CHECK names, per chain) is the model ↔ migration guard
    until `check_models` exists.
36. **Aggregate events are not built yet.** `AggregateRoot` has no `add_local_event` or `add_distributed_event`
    until their drain into `items` exists (stage 3/4), so an event can never be added and silently lost.
37. **`make_library_base(None)`** keeps the M0 evidence tables and the spike test tables in the default schema.
    The evidence tables move to schema `platform` in PR 3a. Data is synthetic before stage 4, so 0001 may be
    rewritten (DELIVERY_PLAN decision 2).
38. **Chains.** The platform chain keeps `public.alembic_version`; each module chain keeps `<schema>.alembic_version`
    and shares `migrations/env.py` (only `version_locations` differ). `manage.py migrate` creates the module's
    schema before its chain (alembic writes the version table first) and records it in `platform.app_registry`.
    `apps.py` is the composition root: the module list, in order.
39. **`live_unique`** makes a partial unique index whose predicate is the class's live condition: `active` for
    `Deactivatable`, `deleted_at IS NULL` for `SoftDelete`, both when both apply. A reactivation that would make two
    live rows share a code is refused by the database (409 through `ConstraintCodes`, with `field`).
40. **`SoftDelete.is_deleted`** is a Python property, not a `column_property` (no query use yet).

## Stage 1, PR 3a (2026-12-08)

41. **Evidence moved to schema `platform`** (supersedes note 37). 0001 was rewritten (synthetic data only, DELIVERY_PLAN
    decision 2): it creates schema `platform` first, then `platform.audit_log` and `platform.security_event`, the guard
    function `platform.evidence_guard`, the triggers and the partitions. The platform chain's version table is
    `platform.alembic_version`; manage.py creates each chain's schema before the chain runs. Nothing is created in
    `public`. Any disposable database made before this change must be rebuilt from empty (tmpfs stacks always are).
42. **`audit_log` has no name columns** (`actor_name`, `on_behalf_of_name` removed; DSC §1.4, DV-8). `security_event`
    still stores the clear `ip` and `user_agent`; the DSC §1.19 split (keyed hashes in `security_event`, clear values
    in `security_event_network`) is open and must land before stage 4 (real data).
