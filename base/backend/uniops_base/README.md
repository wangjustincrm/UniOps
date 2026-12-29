# `app/platform` — back-end foundation

The base classes this service is built on (design `docs/superpowers/specs/2026-10-23-order-bridge-design.md` §13). The Sales module uses them first; whether they move into a shared package is decided after go-live (§14.7).

## Layers of this service

```
app/api           HTTP endpoints — thin; a write request commits by itself, once, when its endpoint returned (`routes`)
app/services      application services (use cases); declare and check their permissions
app/schemas       DTOs (pydantic): shape only — types, lengths, required fields
app/domain        business rules and the status machines
app/models        SQLAlchemy models (sales_* tables)
app/integrations  outside systems: SFTP, external email, X12, the shared EPMS tasks table
app/platform      this folder: generic base classes, no business or integration knowledge
app/core, app/db  settings, auth dependencies, engine/session
```

One-way: `platform` imports nothing else of `app`; `integrations` may import `platform`, never `domain`, `services` or `api`. `tests/platform/test_one_way_dependency.py` enforces both, each with a positive half.

## Transaction contract (one transaction per operation)

- Only the **outermost caller** commits: the HTTP write route (`routes.Router`: once, when its endpoint returned and before the answer is built — not in `get_uow`, which never commits; an endpoint itself never does, unless it says why: `own_commit`) or a job's unit (`pipeline.isolated` — one unit per connection, document or order, FR-OB-50).
- Services, record actions (`run_action`) and the step functions a job runs **never commit**; they flush at most. A service that calls another passes its unit of work along.
- The single exception is the outbox worker: it commits the claim (IN_FLIGHT) and the outcome in two transactions of its own, for at-most-once.
- `tests/platform/test_transactions_and_authorization.py` proves that an operation failing in its second service leaves no row, audit row or outbox row, that a command alone commits nothing, and that nothing is kept twice; `tests/test_write_routes.py` holds every mounted write route to it, and `tests/platform/test_write_routes.py` proves the route.

## Authorization at the service

Each service declares its keys — `read_permission` / `write_permission` on CRUD services, `permission` on a record action (`Action`), `@requires(key)` on any other method — and checks them itself before it reads or writes anything (`authorization.authorize`), so a job or another service calling it is gated the same way. The system actor passes only where `system_allowed = True` / `@requires(key, system=True)` says so. Routers enforce nothing of their own. The unit of work factory carries the checker (`permissions=`); the business code wires the UniOps role matrix there.

## Rules

- **One-way dependency.** Nothing here imports business code (`app.*` outside `uniops_base`). `tests/platform/test_one_way_dependency.py` walks the AST of every module and fails on such an import. It also has a positive test proving the checker catches one.
- **No business names.** No partner, order, document-type, table or switch names appear here. Table names, the task prefix, the document type and the outbound switch names are passed in by the business code. The same test checks for them.
- **Extraction** means moving the folder, adding a package manifest and changing the imports. No code inside the folder changes.

## Modules

| Module | What it gives |
| --- | --- |
| `errors` | `BusinessError(code, message, details)` (409), `InvalidInput` (422), `NotFound` (the one 404, `entity.not_found`: a guard refuses one made by hand); `install_error_handlers(app)` → `{"error": {code, message, details}}`; a request the schemas refuse → `request.invalid` (422) with `details.errors` = `[{field, message}]` and `details.field`; 500 with a correlation id |
| `actors` | `Actor(user_id, name, role)`, `SYSTEM_ACTOR`, `actor_from_token(payload)` |
| `authorization` | `authorize(uow, key, system=)`, `@requires(key, system=)`, `PermissionDenied` (403), `PermissionChecker` |
| `entities` | mixins `Entity`, `CreationAudited`, `Audited`, `Versioned` (optimistic lock), `SoftDeletable` (available, unused in v1; `partial_unique`), `Deactivatable` |
| `values` | `Quantity.to_base/to_ea(UnitTable)` (raises `MissingConversion` / `FractionalQuantity`, never defaults to 1), `Money` (full precision; `rounded`, `line_total`, `total`; refuses mixed currencies and floats) |
| `query` | `QuerySpec`, `SortKey`, `Filter`, `FilterRule`, `Page`; `query_spec` FastAPI dependency (`?page&page_size≤200&sort=a,-b&search&filter=f:op:v&include_historical`) |
| `repository` | `Repository[T]`: `get(for_update)`, `list(spec, open_work=)`, `add`, `soft_delete`; whitelisted sort/filter keys, historical exclusion, stable paging. No `delete` |
| `uow` | `SqlAlchemyUnitOfWork` / `UnitOfWorkFactory(session_factory, handlers=, audit=, permissions=)`: commit = flush, then the in-transaction event handlers, repeated while handlers raise more (at most 10 rounds), then COMMIT; leaving without commit rolls back. `Savepoint`: a part undone with the events it raised |
| `events` | `DomainEvent`, `StatusChanged`, `EventBuffer`, `HandlerRegistry` |
| `audit` | `AuditTrail(model).attach(session)`: fills created/updated by from the actor; writes one row per change of an `Audited` entity (`AuditRecordMixin` columns) |
| `auditing.sql_store` | `SqlAuditingStore(session_factory, log_model, action_model)`: the request log in the module's own tables (`AuditLogMixin` / `AuditLogActionMixin`), written in a session of its own so a failed request's log is kept; Login-as and network zones on the row; action parameters masked |
| `append_only` | `install(conn, prefix, tables, log_table)`: triggers refuse UPDATE / DELETE / TRUNCATE on the named tables unless the transaction called `<prefix>_break_glass(reason, who)`, which writes a `cli` log row and lasts one transaction |
| `audit_log` | `audit_log_module(log_model=, action_model=, change_model=, record_types=)`: keys `audit.read` (+ children `audit.read_all`, `audit.export`) and `audit.requests.read`; the Changes list `/audit-changes` (row access: the record type's read and its data scope as a subquery, a part follows its root, deleted records and other tables `read_all` only) and `/audit-changes/{id}` (values masked, hidden fields left out and counted); each change names its record (`title=` of the record type, else "#id") and links it while the reader may open it; its CSV export needs `audit.export` (the rows as the reader sees them, never a value of a change; `Resource.export_audited`: every export kept in the request log with its query); the Requests list `/audit-logs` (presets all / failed / changed / background / Login-as; never exported) and `/audit-logs/{id}/detail` (the changes the reader may see, the rest counted) |
| `state` | `StateMachine(table, name, field=, initial=, holds=)`: `can`, `pairs`, `transition` (raises `state.invalid_transition`, emits `StatusChanged`); hold states remember `<field>_before_hold` |
| `services` | `ReadOnlyService`, `CrudService` (create / update with `exclude_unset` and version / deactivate; hooks `validate_create`, `before_update`, `after_delete`; `export_csv`; `import_csv` validates every row and is then all-or-nothing, with a `dry_run` plan; the key column is never an update field, a jsonb cell exports as JSON; a CRUD write's audit rows carry the operation — `create`, `update`, `deactivate`, `import.csv` — as their reason unless the caller set one). All check their declared keys first |
| `routes` | `Router` (an `APIRouter` whose writes commit by themselves: after the endpoint returned, before the answer is built; nothing on an error; a read never), `own_commit(reason)`: a route that decides for itself and says why |
| `resource` | `Resource(path=, get=, detail=, suggest=, export=, export_audited= (the export always kept in the request log), history=, attachments=, files=, actions=, computed=, …)`: what a list offers, declared once on its service; three levels, field by field: `ResourceOptions` → a base class → the service. `/meta` says it (`capabilities`) |
| `crud_router` | `resource_router(ServiceClass, uow=, custom=)` — every route the service's `resource` declares: list, meta, suggest, export.csv, import.csv, record actions, history, files; then `custom` (the list's hand-written routes); then GET /{id} (or its detail) and, for a `CrudService`, create, update, deactivate. No permission check of its own; each write commits by itself |
| `parts` | `PartOf(Root, "fk")` on a part's model: a part made, changed (by its real history) or deleted moves its root's version and updated_* — once per root and flush, never a root made in the same transaction; the root is locked first (`commands.lock`: locked and read again), the tests refuse a part written before (`tests/root_locks.py`); no bulk SQL on a part (`tests/test_parts.py`). `made`: what this transaction made. A part without `Audited`'s columns says which of its rows the audit keeps: `__audited_rows__` |
| `clock` | `clock()` (`now`, `today`, `to_business`, `at`, `normalize`), `FixedClock`, `business_date_sql` / `business_time_sql`: one now and one business day (`ClockOptions`) |
| `settings_group`, `settings_router` | `SettingsGroup` (a settings form: its fields, permissions, checks, path) and `settings_router(Group, uow=)`: its GET and PUT |
| `files` | `read_upload(file, limit)`: what a person sends, read bounded; `FileResult`, `content_disposition(name)`: a file's name may hold any character (RFC 5987) |
| `outbox` | `Outbox(model)`: `add`, `requeue`, `waiting` (is an effect of these kinds still under way for this entity: pending, sending, unknown); `OutboxWorker(outbox, kinds, uow_factory)`; `RetryPolicy`, `ONCE`, `retry_while_not_accepted(n, backoff)`; `NotAccepted`, `AcceptedThenFailed`; `OutboxRecordMixin` |
| `registry` | `Registry[K, V]` for strategy lookup (parsers, builders, senders) |
| `guard` | `GuardedGateway(inner, settings=, guarded={method: switch}, reads=, allow=, summarise=, on_refused=)` — an allow-list, the only reader of the outbound switches; `Suppressed`, `Refused`. It knows no integration: each integration module supplies its own write/read lists |
| `pipeline` | `Step`, `CycleContext`, `StepResult`, `isolated(unit, fn, uow_factory=, log=)` (a job's unit boundary: commits the unit, or rolls it back and reports; never re-raises), `run_steps` |
| `jobs` | `ScheduledJob` (advisory lock, RUNNING row with heartbeat, stale closure, interval/pause read every tick; `tick` = `claim` + `execute`, so a "Run now" claims in the request and runs in the background; an optional `scope` makes single flight per (job, scope); hooks `due` — when an unforced claim runs — and `on_closed`), `RunRecordMixin` (with `scope`), `Background` (`spawn` / `drain`) |
| `settings_registry` | `Setting(key, default, parse, validate)`, `SettingsRegistry(model)` with a short-lived cache; `SettingRecordMixin` |
| `container` | `gateway(settings, real=, fake=, guarded=)` — fake in the test environment, real behind the guard elsewhere |
| `records` | `Record` (class keywords `record_type=`, `label=`, `read=`, `write=`, `parent=`, `key_field=`), `RecordType`, `RECORD_TYPES`, `Capability` (`configure` at class creation, `finalize` from `finalize_record_types()`), `validate_record_types(types, known_permissions)` |
| `record_events` | `RecordEvents(buffer).attach(session)`: `RecordCreated` / `RecordUpdated` (the changed field names) / `RecordDeleted` for every record flushed through a unit of work; the unit attaches it itself |
| `permissions` | `PermissionDefinitionProvider`, `PermissionDefinitions(providers, known_features=)`: groups, a parent tree, `requires_feature`, `external`, `included_in` (a narrow key held by whoever holds a broader key of its group; one level; the permission tree and the role matrix name it in words); `is_granted(key, granted=, feature_on=, external=)` — an unknown key or a broken chain denies |
| `identity` | phase 1: `User`, `Role` (with `is_default`: given to every new user), `UserRole`, `RolePermission`, `UserPermission` (a key given to one person directly) on `IdentityBase` (retire-only grants: revoked, never updated or deleted; the rows are the history); `grants` (BaseApp's gate: every live source of an active person — direct ∪ role ∪ organization unit — from ONE statement, `access.KEY_SOURCES`, which `held_keys` and the screens' `key_sources` both read; per request; no built-in administrator); a role's or a person's keys change by a delta (`PATCH {add, remove}`: a key not named, such as one whose feature is off and the tree hides, is never dropped); `principal_by_login` / `principal_by_id` (401 for an unknown or deactivated person); `MODULE` (Users / Roles resources, a role's permissions, a person's roles, the permission tree — each behind its `identity.*` key); organization units (P1.1b slice 3: `OrgUnit` is a `Hierarchical` tree served by `org_units.OrgUnitTree` over `tree_router` at `/identity/org-units`; `OrgUnitMember` / `OrgUnitRole` are retire-only grants; a member holds the roles of the unit and of every active unit above it, each role still within its own zone); Login-as (P1.1b slice 4, `identity/impersonation.py`: key `identity.users.impersonate` behind the env-ceiling feature IDENTITY_IMPERSONATION, a reason, 30 minutes, the session in X-Impersonation re-checked on every request from that request's network by the module's actor resolver, no identity writes during it, both people on the audit rows; `identity_impersonations` is the session log); sign-in through an OpenID provider (P1.3, `identity/sign_in.py` + `identity/oidc.py`: `OidcSignIn` is BaseApp's `actor` and mounts `/auth/login|callback|logout|failed`; authorization code + PKCE completed by the server, a server-side session behind the `__Host-session` cookie (only its hash stored), CSRF on every unsafe method, idle 30 min / absolute 12 h, a person found by (issuer, subject) in `identity_external_identities`, never by e-mail; Login-as then rides on the session row, every tab; deactivation revokes the sessions); `seed.ensure_role` / `ensure_user` / `ensure_org_unit` (create only what is missing); `GrantService` refuses self-escalation — nobody grants or revokes their own roles, a role is granted, revoked or retired only by someone holding every live key of it, a key added to a role or taken from it must be held (by the same gate, `authorization.may`; a dead key is taken away freely), a person is deactivated or reactivated only by someone holding every identity key they could hold, nothing leaves nobody who can manage access (see "Identity: nobody is locked out"), a unit's role (R7), a membership (R8), a move (R9) or an archive needs every key it gives or takes, and nobody changes their own units (R1): stricter than ABP, which lets anyone with the role/permission-management keys grant themselves anything |
| `network` | network zones (P1.1b §10): `ZoneResolver.from_env()` (NETWORK_ZONES = CIDRs, NETWORK_ZONE_INGRESS = the edge's entry point stamped in `X-Uniops-Ingress`, NETWORK_ZONE_REQUIRE = `all` (default) / `any`, TRUSTED_PROXIES, EDGE_ADDRESSES; NO defaults: unset, every zoned key is held by nobody and the start says so); `resolve` once per request in the auditing middleware (X-Forwarded-For and X-Uniops-Ingress believed only from a trusted proxy, otherwise ignored and logged; XFF right to left; unknown = no zone), attached as `Actor.network`; the start refuses a zone whose CIDRs hold a trusted proxy, an edge address or a Docker range seen on the machine. A key (`zones=`), a module (`ModuleDef.zones`) or a role (`Role.zone`, changed by `PATCH /identity/roles/{id}/zone`, R14: needs every key of the role) counts only from its zones; a refusal for the network is 403 `auth.network_zone` with the zones, the ip and the entry point; `/me` adds `network` and `elsewhere` |
| `record_refs` | `StoredRef(table, column, ALIAS \| TABLE, aliases=)`, `RECORD_REFS`: what a stored (type, id) value means — a fixed word per record type, or the record type's table name; `record_type_for`, `alias_of`, `tables_of` (one table, one record type) |
| `record_access` | `RecordAccess(types, visible=)` / `RECORD_ACCESS`: the read contract — `may_read(uow, key, id, by_pk=)` checks the type's read and its parents' (403), then the row and its parents there and visible (one 404 for hidden and missing); `may_write` (unused until F0.3); `visible_ids`. `visible` is the data-scope hook, `unrestricted` until F0.3 |
| `tree` | `Hierarchical` (a type that is a tree of itself: `parent_id`, `path` "/1/4/17/", `depth`; not `parent=`, which joins two types), `Classified(classified={name: column})` (a record filed under trees; one record may be in several). `add`, `move` (under the tree's advisory lock; a move under itself or below is `tree.cycle`), `check_can_archive`, `path_problems`, `rebuild_paths`; in SQL `under`, `child_of`, `rollup` (a fact counted once at every node above it), `rollup_level` / `rollup_total` (one level of it with sums of the records' own measures, and its total). Text paths, no ltree (PostgreSQL 15) |
| `rollup` | `RollupService` (phase 2 gap 13): one level of a `Hierarchical` tree measured over a list's records — per node the records filed at it or below (once each), `sums` (summable, no currency) and a `split` field counted apart; the parent's total, what is at the parent itself, what is filed nowhere. Read through the list's own query and filters, inside the data filter (a person counts only rows they could open); a node is named to `tree_read` holders, to others only where they have records; a hidden sum is absent, a masked one `withheld` with words (as the list's totals, `Total.withheld`). `rollup_router(service, uow=, prefix=)`: `GET ?parent=&filter=…` |
| `seeds` | `SeedItem`, `SeedContributor`, `SEED_CONTRIBUTORS`, `seed_plan(contributors)`: what a fresh database needs, declared; nothing here writes |
| `notifications` | phase 2 gap 3 (`docs/design/notification-rules.md`): "when this happens, tell these people". A module declares `ModuleDef.notification_events` (`NotificationEvent`: on a record created / updated, or raised with `notify(uow, EVENT, record, …)`; its text in the code, a subject of `safe_for_subject` variables only, every value escaped in the HTML part); `notifications_module(rule_model=, record_model=, email=, internal_domains=, public_url=, title=)` brings the rules (`/notification-rules`: users, roles, the record's person and their managers, external addresses masked; a test to oneself) and the history (`/notifications`). Several rules per event, a person told once. Sent after the commit by a background task: 3 tries, no outbox table, so a mail waiting when the server stops is not sent later and reads UNCONFIRMED. E-mail only until the base has a task table. Only who may read the record is told (#3); a task given to a role is opened only when at least one holder may read the record, and then every holder sees it, also one who cannot read the record (its title uses the field defaults; notification-rules.md "Open after #3") |
| `migrations` | phase 2 gap 1 (`docs/design/migrations.md`): `Chain` (a table owner's prefixes and version table `alembic_version_<name>`), one Alembic `env.py` for every chain, `runner.migrate(url, chains)` (each chain under its own advisory lock: upgrade, or adopt tables made by `create_all` by comparing them with the first revision, then stamp), `ops.refuse_if_rows` (a downgrade that would lose rows refuses), the CLI `python -m uniops_base.migrations`; the chains `identity.migrations.CHAIN` (base) and `identity.provider.migrations.CHAIN` (provider, added by `with_provider`); `ModuleDef.chains` and `schema_check.check_heads` (start-up refuses a chain not at the code's head) |

## Identity: nobody is locked out (roles/access gap #1)

A lesser administrator cannot lock out a stronger one, and no change leaves the identity screens without someone who
can give access back. The holding checks go through one helper (`identity/services.py` `_lacks`, the gate
`authorization.may`); a *dead* key — no module defines it any more, or its feature is off — counts for nobody, so it
neither blocks a check nor needs one.

| Change | Who may (403 when not) |
|---|---|
| Deactivate or reactivate a person (`user.deactivate_escalation`, `user.reactivate_escalation`) | someone holding every **defined `identity.*` key** the person could hold, from any zone, active or not. Only the identity keys count: lockout and takeover need them, and someone leaving with a key nobody else holds (an auditor's) must still be deactivatable. Never yourself (`user.deactivate_self`). |
| Retire a role (`role.retire_escalation`) | someone holding every key the role gives (as revoking it, R2: retiring takes it from everyone holding it). |
| Take a key from a role (`role.permission_escalation`) | someone holding that key (it is taken from everyone holding the role). A dead key is taken away freely, which keeps the way out for a role that still names one. |

**The last holder** (`identity/lockout.py`, 409 `identity.last_holder`, "This would leave nobody who can manage
roles."): no change may leave zero ACTIVE people holding `identity.roles.manage` or `identity.users.roles` (any zone):
a person deactivated, a role retired, a key taken from a role or a person, a role taken from a person or a unit, a
membership ended, a unit archived or moved. The change is checked after it is flushed, in its own transaction, and
undone when refused. A database where nobody holds them yet refuses nothing.

**Break-glass** — the recorded way back, from the server only (no web endpoint):

    python -m uniops_base.identity.break_glass <package.module:app> --login X --reason "..." [--role admin] [--apply]

`<package.module:app>` is the application (a BaseApp, or a function building one, e.g. `my_app.main:build`): its
database (from its own settings), its security log and its roles. For person X it reactivates them if needed, gives them
the system role `--role` (default `admin`) if they do not hold it, and gives that role `identity.roles.manage` and
`identity.users.roles` back if someone took them away. Each change is a normal audited row by "break-glass", with the
reason; then one security event `break_glass_admin` lists exactly what changed. Without `--apply` it is a dry run: the
same list, nothing written. Nothing to do: nothing is written and no event. It prints one JSON line (scripts.py: on a
failure only the error's type, exit code 1).

## Identity: the security events (#14)

`security.emit` writes each one as a line on the `uniops_base.identity.security` logger and, where the app installs a
security log, as a row there. A change of who may do what writes its audit rows **and** an event. That event names
who did it (`user_id`, `user_name`, and `login_as_by` during a Login-as), whom (`target_user_id`, `target_name`),
what, and why (`reason`: the change's audit reason). A role is named by `role_key` and `role_label` (shown as
`role_key` below); the Security tab's sentence uses the label.

| Event | What | Where |
|---|---|---|
| `user_role_granted` / `user_role_revoked` | `role_key` | a person's roles |
| `user_permissions_changed` | `added`, `removed` (a reset: everything removed) | a person's own keys |
| `role_permissions_changed` | `role_key`, `added`, `removed` | a role's keys (its own route, and the role screen's one change) |
| `role_retired` | `role_key` | a role retired (everyone holding it loses it) |
| `role_default_changed` | `role_key`, `is_default` | a role's Default switch (on: every new person gets it) |
| `role_zone_changed` | `role_key`, `zone_from`, `zone_to` (null: anywhere) | where a role's keys count from |
| `data_access_changed` | `role_key` or `org_unit`, `record_type`, `rule_action`, `mode` | the rows a role or a unit gives (one per cell) |
| `field_access_changed` | `role_key` or `org_unit`, `record_type`, `field`, `level_from`, `level_to` (`default`: none set) | a field level of a role or a unit |
| `org_unit_role_added` / `org_unit_role_removed` | `org_unit`, `role_key` | a unit's roles |
| `org_unit_member_added` / `org_unit_member_removed` | `org_unit` | a unit's members (they hold its roles) |
| `user_deactivated` / `user_reactivated` | — | a person |
| `break_glass_admin` | `login`, `role`, `changed` | the break-glass script |
| `impersonation_started` / `impersonation_ended` | `target_*`, `reason`, `cause` | Login-as |
| `starting_set_applied`, `user_email_changed`, `sessions_revoked`, `sign_in_account_linked` / `_unlinked` | | as named |
| `login_succeeded`, `login_failed`, `logout`, `backchannel_logout_refused`, `idp_*` | | the sign-in and the provider |

The access-change events above (from `user_role_granted` to `user_reactivated`) are sent once the change is
committed (`uow.after_committed`, #14a): a refusal or failure later in the same request, or an undone savepoint,
undoes the rows and drops the event with them. The other identity events are sent as they happen. Not evented
(their own screens keep a history with a reason): a unit's manager or attribute, a role
created or cloned (it gives nothing until granted, and its grant is evented).

## How another module would adopt these (the user, 2026-11-30: built for any module, used by Sales only for now)

Nothing in these modules names Sales: each takes the module's own data as input. Sales' wiring lives in `app/core` and `app/models` only, and is the worked example.

- **Record** — the module's models inherit `Record` and declare a key with its own prefix (`epms.purchase_order`, never a table name) plus the module's read/write permission keys. It gets a registered `RecordType` per model: links, references, record events and, later, access rules work on it with no further code. Sales: the class lines in `app/models/*`.
- **Record events** — nothing to declare: a model that is a record and is written through the platform unit of work raises `RecordCreated` / `RecordUpdated` / `RecordDeleted`. The module subscribes with `HandlerRegistry.on(RecordEvent, handler)` when it wants them. Writes outside a unit of work (raw SQL, bulk statements) raise none.
- **Permission provider** — the module writes one `PermissionDefinitionProvider` with its group and key tree and builds `PermissionDefinitions([provider], known_features=…)`; its `check_permission` asks `is_granted` with a `granted` callback to identity. It gets parent-before-child, feature and external rules, and an unknown key denied. Each key still ships as an identity migration; a drift test keeps both equal. Sales: `app/core/permissions.py`, `app/core/deps.py`.
- **Children and stored references** — a child record says `parent=` and `parent_key=` (or has `__part_of__`); a column that names a record of any type is declared once in `RECORD_REFS`. Whatever is read about one record by (type, id) — its files, history, links — first asks `RECORD_ACCESS.may_read`. The module gets parent-follows access, one 404 for hidden and missing, and a single place where data scope will plug in. Sales: `app/core/record_refs.py`, `services/record_files.py`, `CrudService.history`.
- **Trees** — a type that is a tree of itself inherits `Hierarchical` (its nodes are created with `tree.add` and moved with `tree.move`, never by writing `path`); a record filed under a tree inherits `Classified` and names the column per tree. It gets subtree conditions (`under`, `child_of`) for lists, reports and later access rules, and roll-ups that count a record once per node. Proven on a generated tree of eMaint's shape (7,143 nodes, 52,005 multi-asset links): `tests/platform/test_tree.py`.
- **Seeds** — the module registers one `SeedContributor` in `SEED_CONTRIBUTORS` listing its permission keys, record types and settings as `SeedItem`s. It gets one `seed_plan` for a test database or a dev server, with a (kind, key) declared twice refused. Sales: `app/core/seeds.py`.

## Retry policy per outbox kind (product owner, 2026-10-27)

- **File puts and API writes** use `ONCE`. A failure marks the row FAILED and calls `on_failed`; only a person retries, through `requeue`. On a manual retry the effect gets `ctx.manual=True`, so it can read the remote state first and write only what is missing.
- **External email** uses `retry_while_not_accepted(n)`. It is retried only on `NotAccepted`. On `AcceptedThenFailed` the row is DONE and the email is never resent.

Moved out to `app/integrations/` (STEP 1, 2026-10-29): `sftp` and `email` (protocols, fakes, guarded/read lists, summaries), `x12`, `epms_tasks` (the shared Task Inbox table and `TaskService`).

## Third-party dependencies

SQLAlchemy (asyncio), asyncpg, pydantic, FastAPI, asyncssh (SFTP, `uniops_base/sftp.py`), reportlab (PDF: `uniops_base/pdf.py` and its adapter `uniops_base/documents/reportlab_renderer.py`, the only two that import it; services build a `documents.Document`, docs/design/record-pdf.md). httpx (HTTP APIs) and aiosmtplib (email) come with their gateways.

**Pins are exact (`==`) and equal to Sales' own: base and Sales move them together, in the same change.**

**The `provider` extra** (`pip install uniops-base[provider]`, `requirements-provider.txt`): authlib, joserfc and bcrypt
are needed only by a module that hosts the identity provider (`uniops_base.identity.provider`). A module that only signs
in through it installs `uniops-base`: `uniops_base.identity` and its OIDC client need PyJWT and cryptography, not these.
Without the extra, importing the provider refuses with `ImportError: ... install uniops-base[provider]`
(`tests/test_provider_extra.py`). The demo hosts the provider and installs the extra.

## Deployment notes

- **SFTP needs a local user name.** asyncssh asks `getpass` for the local user before it connects. A container that runs as a numeric uid with no passwd entry and no `LOGNAME`/`USER` fails every connection. Set `LOGNAME` (any name) in the service's environment, or run as a user that exists in the image.
- **PDF needs a CJK font for Chinese text.** Helvetica has no Chinese glyphs: without the font, Chinese prints as boxes or blanks, and the service logs once: `PDF: no CJK font at <path>; Chinese text will not print`. Set `PDF_CJK_FONT` to a TrueType file (WenQuanYi Zen Hei, `.ttc`), or install `fonts-wqy-zenhei` in the image (the Debian path is the fallback). `scripts/cjk_font.sh` fetches it for tests and the demo into the git-ignored `.fonts/`. The font is GPLv2 with the font embedding exception, so embedding it in a PDF is fine.

## Tests

`tests/platform/` runs only in a throwaway container against a database whose name ends in `_test`, using its own `pt_` tables. Never run it with the host `.env`.
