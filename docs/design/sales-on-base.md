# Sales on the base: how Sales adopts `uniops_base` and `@uniops/base-ui` (plan, r1, 2026-12-18)

Status: for after demo v1 (user, 2026-12-18)

Written from a read-only comparison of Sales (`dev/amir` at fae43b094) with the base (`feat/base-demo` at 99fb5f953).
Nothing in Sales was changed. Sizes are rough; anything marked UNVERIFIED was not run.

## 1. Where things stand

- **Merging is clean.** feat/base-demo branched from dev/amir at 26f681cf2 (12-10). Its commits touch only `base/`,
  `demo/` and `docs/`: no Sales file, no `packages/`, no compose file. Bringing the base into dev/amir cannot conflict
  with Sales code.
- **The backend base is a superset of Sales' `app/platform`**, with one exception (below). Every Sales platform file
  has its counterpart in `uniops_base`; most differ only by additions.
- **base-ui has every Sales `platform-ui` file plus about 78 more**, with one exception (below).
- **BaseApp does not force the base's identity.** `BaseApp(actor=…, grants=…)` takes any actor dependency and any
  grants function, so Sales can move onto BaseApp and keep its Portal token and its `uniops_authz` grants. Only data
  rules (P1.2), field levels (P1.4), Login-as and the OIDC sign-in need the base's `identity_*` tables.
- **The database change for the platform swap is small:** 5 nullable columns (`sales_audit`: `impersonator_user_id`,
  `impersonator_name`; `sales_audit_logs`: those two and `network_zones`). The base's start-up schema check refuses to
  start without them.

### Where the base is weaker than Sales today (port first)

1. **`included_in` on permission keys** (Sales 2b35d7b9e, 12-14). Sales: `sales.order.create` is included in
   `sales.order.operate`, `sales.transfer.create` in `sales.transfer.manage`. Without it an Operator is refused Create
   Manual Order and Create Transfer.
2. **The 12-17 column header marks** (cc2ae1a33, 10a2df122, fae43b094): the marks are the buttons, grouping has a
   direction, a tap on a collapsed header does nothing.
3. **Exports Sales imports by subpath:** `testing`, `takeViewRequest`, `takeOpenRequest`, `ViewsClient`, `SavedView`.

## 2. Packaging

- **Backend: a monorepo path dependency**, as Sales already does with `packages/authz`. Production image:
  `COPY base/backend /base/backend` and `pip install /base/backend`. Dev: mount it and install editable (a plain
  install makes the mount do nothing). The provider's libraries (authlib, joserfc, bcrypt) are the `provider` extra
  (`uniops-base[provider]`), since Sales is a client, not a host. Checked 2026-12-29 in a throwaway python:3.12-slim:
  Sales' requirements, `packages/authz` and the base resolve in one `pip install` (`pip check` clean, python-jose
  3.3.0 beside joserfc/authlib), and `app.main` imports beside `uniops_base` (286 routes, no DB). Pins are exact and
  equal to Sales': they move together.
- **Web: `"@uniops/base-ui": "file:../base/web"`**, as with `@uniops/shell`. Sales' Dockerfile already uses
  `npm ci --install-links`; add a `COPY base/web`, `optimizeDeps.exclude`, and the base-ui stylesheet import. Copy the
  demo's freshness guard (`demo/web/scripts/base-ui-fresh.mjs`): `--install-links` makes a copy that never refreshes,
  and dev2's vite must be restarted after a sync.
- Rejected: keeping the copy in `app/platform` (it has already drifted), a private package index (none exists), a
  vite alias to the source (duplicate React), root npm workspaces (touch every module).

## 3. Adoption order (one area at a time, each behind Sales' own tests)

| Step | What | Size | Proof |
|---|---|---|---|
| 0 | Decisions (§5) | — | — |
| 0 | A parity check of Sales' platform and platform-ui against the base, porting anything newer, just before adoption starts | S | Sales' own tests for what is ported, run in the base |
| 1 | Port into the base what Sales has and the base lacks (§1 list) | S | Sales' own tests for them, run in the base |
| 2 | Bring the base into dev/amir and package it; imported nowhere yet | S | the Sales image builds; the full Sales suite unchanged |
| 3 | **Backend platform swap**: `app/platform` becomes an alias of `uniops_base` (`sys.modules`), in one commit, then a mechanical rewrite of the ~305 imports. Before it: revision sales41 adds the 5 columns | M | all Sales tests (incl. `tests/platform/*`), route-permission and guard tests, `test_migration_sales41`, a guard that `app.platform.X is uniops_base.X` |
| 4 | Composition root: `BaseApp(actor=Sales token actor, grants=authz adapter that also requires a role, modules=[sales])`; CORS, `/health`, the scheduler as hooks | M | principal, authorize, route-guard tests |
| 5 | **Web library swap**: `@/platform-ui` → the package, then rewrite ~204 imports and delete the copy | M | Sales' web tests via the npm scripts, `e2e:responsive`, a real browser |
| 6 | Shell: AppLayout + SalesTabBar → AppShell with a Sales access adapter (Portal exits stay Sales') | M | tab and drawer tests, a real browser |
| 7 | Audit log and security log pages from the base | M | audit-log and security-log tests, the append-only tests |
| 8 | Help, scripts, roll-up | S each | their tests |
| 9 | Each remaining base gap (e-mail, notification rules, tasks, connections, SFTP, file register, record files, PDF, Health) as the base builds it | M–L each | Sales' tests for that area |
| 10 | Identity: `identity_*` under the base's migration chain, people moved into the base, `sales.*` grants moved there; then data rules and field levels per Sales type | L | — |
| 11 | Sign-in through the UniOps provider (needs the Sales API on the page's origin) | L | real browser |

Steps 1–8 need nothing from EPMS or Portal. Steps 10–11 do, and each is its own approved release.

## 4. Risks and how they are contained

1. **Two copies of the platform in one process** (module-level registries, listeners, clock): swap through the alias in
   a single commit, and keep a test that the two names are the same objects.
2. **Behaviour changes that come with the base's improvements:** a 422 now carries a message in words; the client
   address comes from the network resolver (X-Forwarded-For only from trusted proxies); filters and sorts on masked
   fields are refused; network-zone refusals; audited exports. Each is listed for the user, and the full suite runs
   before and after under the same conditions.
3. **Live migrations on the shared database:** additive only, revision ids of 32 characters or fewer, a dev2 backup
   before migrating; the schema check refuses a stale database.
4. **Drift while Sales keeps moving:** from the day of step 2, a generic change goes to the base first, and a check
   compares the two trees until `app/platform` is gone.
5. **A stale web copy:** the freshness guard, and a vite restart on dev2.
6. **Dependency pins** entering the Sales image: build-tested in step 2.

## 5. Decisions for the user

1. **"Base first":** from step 2 on, generic changes are made in the base, not in Sales. Recommended: yes.
2. **Permission key names:** the base's audit keys (`audit.read`, …) are not prefixed by module. Keep one shared set
   for every module, or prefix per module (`sales.audit.read`). Recommended: one shared set.
3. **The 422 wording and the client address** (risk 2): take the base's behaviour. Recommended: yes.
4. **Filtering on masked fields** (p1-4 Q8): refused for people who see the field masked. Recommended: yes; it can
   change what a Sales user may filter on Customers.
5. **When to start:** steps 1–2 right after the base's migrations (gap 1), or after all remaining gaps. Recommended:
   right after gap 1, since steps 3–8 do not need the other gaps.
