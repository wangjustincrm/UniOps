# Moving today's UniOps identity into the base's `identity_*` tables

Status: DRAFT for review (2026-12-29). Design only: nothing is built, and no database was opened to write this.

Why: Sales is to sign in through the base (its own OpenID provider, `docs/design/identity-provider.md`) and to keep
its grants in the base's identity (`docs/design/sales-on-base.md` step 10, `docs/design/phase-2-plan.md` gap 17, Q1).
For that, the people, the Sales roles and their grants must exist in `identity_*`. This note maps what UniOps keeps
today onto those tables, says what must be cleaned first, and picks the tool.

Everything about today's system is read from `origin/main` at d1741955a with `git show`:
- `identity-api/app/models/{user,authz,config}.py`;
- `identity-api/alembic/versions/0002`–`0031`;
- `identity-api/app/api/v1/{auth,authz}.py`, `app/crud/user.py`, `app/core/security.py`;
- `packages/authz/uniops_authz/core.py`;
- `sales-api/app/core/{deps,permissions}.py`, `app/integrations/epms_users.py`, `app/services/system/principals.py`;
- `epms-api/app/models/{user,department}.py`, `epms-api/app/api/v1/users.py`.

The base side is `base/backend/uniops_base/identity/models.py`, `identity/provider/models.py`, `provider/crypto.py`,
`provider/pages.py`, `identity/sign_in.py`, `identity/access.py` and the chain `base01`–`base05`. No row counts are
known: §4 holds the read-only queries that would give them.

This note extends `identity-provider.md` §11 M0, which already plans to copy the credentials. It does not change §11's
order (M0 to M3).

## 1. Today, in short

- **People** live in the shared `users` table of the EPMS database. Its schema is owned by epms-api's Alembic, and
  identity-api, approval-api, mdm-api, finance-api, booking-api and Sales keep mirrors of it.
  - The columns are `id` (uuid), `email` (unique, **case-sensitive** index), `hashed_password`, `full_name`, `role`
    (the PRIMARY role code), `department_id`, `supervisor_id`, `is_active`, `mfa_secret`, `mfa_enabled`,
    `teams_account`, `must_change_password`, `password_changed_at`, `notification_channel`, `erp_person_code`,
    `erp_imported`, `signature_image`, `created_at` and `updated_at`.
  - Sign-in looks a person up by `email == lower(typed)`. Every writer in epms-api lowercases the address, so a row
    stored with capitals can never sign in today.
- **Roles** are `role_defs` (`code` PK, `label`, `sort`, `is_active`, `assignable_as_primary`).
  - A person holds a primary role (`users.role`) plus additional roles (`user_roles`, with no history columns).
  - Additional-only roles (`assignable_as_primary = false`) are `erp_pa_officer`, `payment_officer`,
    `finance_director` and every Sales role.
  - "Post" roles are singletons: `gm`, `opm`, `vendor_manager`, `finance_manager` and `procurement_manager` may each
    be held by one active person (0003, `_post_conflict`).
- **Keys** are rows in `permission_defs` (`key`, `module`, `label`, `sort`), one table for every module.
  - Grants live in `role_permissions` (a row means granted, with `updated_by`/`updated_at`) and
    `role_permission_locks` (forced grants the screen cannot clear).
  - Effective permissions are the union of `granted` and `locked` over the primary role and the active additional
    roles.
  - **`system_admin` passes every check** in `require_permission` / `has_permission`, which Sales uses. The
    `/me/permissions` matrix does not apply that rule (0013).
- **Sales** declares 11 keys in code (`sales-api/app/core/permissions.py`, held equal to the migrations by a test):
  `sales.read` and its children `sales.order.operate`, `sales.file.retry`, `sales.transfer.manage`,
  `sales.inventory.adjust`, `sales.invoice.manage`, `sales.config`, `sales.settle`, `sales.customer.read`,
  `sales.order.create` and `sales.transfer.create`. The last two are `included_in` the operator's broad keys.
  - After 0031 the roles are Sales Viewer (`sales_viewer`), Sales Operator (`sales_operator`), Sales Finance
    (`sales_finance`) and `system_admin`.
  - `sales.config` is held only through `system_admin`'s short-circuit: no role row grants it any more.
  - `sales.operations.read` (feat/sales-menu-roles) is not on main. If that branch merges first, it is one more key
    to move.
- **Second step**: an e-mailed code, either on for everyone (`company_config.mfa_enabled`, where a missing row means
  on) or on per person (`users.mfa_enabled`). `mfa_secret` is unused.
  - Password expiry is `company_config.password_expiry_days`. NULL means never, and so does a NULL
    `password_changed_at`.
- **External sign-in**: none. identity-api and Portal hold no OAuth, OIDC, SAML or Entra code, so there is no
  (issuer, subject) anywhere.
- **Org structure**: `departments` (epms-api: `code` unique, `name`, `is_active`) and `users.department_id`;
  `users.supervisor_id` points at a person. There are no zones.
- **Hashes**: passlib `CryptContext(["bcrypt"])` with bcrypt 4.0.1, so the strings start `$2b$`, cost 12 (passlib's
  default) unless some were made elsewhere.

## 2. The map, part by part

### 2.1 People: `users` → `identity_users` + `identity_credentials` + `identity_external_identities`

**One to one:**

| Today | Base | Note |
|---|---|---|
| `users.id` | `identity_users.user_id` | Kept as it is, so every `created_by`, task owner and audit actor Sales stored still names the same person. `identity_users.id` (int) is new. |
| `full_name` | `display_name` | NOT NULL on both. A blank name needs a value (§3). |
| `email` | `email` | Copied as stored, trimmed. base03's index is unique on `lower(email)` over non-blank values. |
| `is_active` | `active` (`Deactivatable`) | |
| `hashed_password` | `identity_credentials.password_hash` | Copied **as is**. `$2b$` verifies with the `bcrypt` library, and passlib's 72-byte cut is kept (`crypto.py`). A hash below cost 12 is rehashed at the next sign-in (`needs_rehash`). `password_hash` is `String(100)`; a bcrypt string is 60. |
| `must_change_password` | `identity_credentials.must_change` | |
| `password_changed_at` | `identity_credentials.changed_at` | NOT NULL in the base. See below. |
| `mfa_enabled` | `identity_users.ask_sign_in_code` | Means something only with mode `per_user` (base05). |
| `company_config.mfa_enabled` | `identity_sign_in_code.mode` | true or no row → `everyone`; false → `per_user` (the people with `mfa_enabled` keep it). Never `off` without the user's word. |
| `company_config.password_expiry_days` | the provider's `limits.password_expiry_days` | A setting, not a row: NULL → 0 (never). |

**Base has, with no source:**

- `login` (unique, `String(100)`, never changed). Recommended: `lower(email)` at the move. The sign-in page matches
  the login or an e-mail only one person has (`pages.py FIND_PERSON`), so people keep typing their address.
  - A later change of address does not change the login. The page still finds the person by the new address.
  - A person with no address needs another login (§3, Q2).
- `identity_external_identities`: **every moved person needs one live row**, `issuer` = the base provider's issuer
  URL and `subject` = `str(user_id)`. The base's sign-in finds the person only by (issuer, subject)
  (`sign_in.py FIND_USER`) and never by e-mail. Without the row, a person who passes the provider gets "nobody".
  The import writes them with reason "moved from identity-api".
- `identity_credentials.changed_at` for a NULL `password_changed_at`: write the move's time. Today NULL means
  "never expires". With expiry 0 nothing changes. With a policy, those people's clock starts at the move instead of
  "expired at once". Say so in the release note.
- The audit columns (`created_by*`, versions): the import runs as the system actor, with a reason.

**No home in the base (they stay in EPMS's `users`, untouched):** `role` (see §2.2), `department_id` (§2.4),
`supervisor_id`, `teams_account`, `notification_channel`, `erp_person_code`, `erp_imported`, `signature_image`,
`mfa_secret` (unused; never copied).
- Sales reads none of these: `integrations/epms_users.py` reads only `id`, `email`, `full_name` and `is_active` (who a
  notification rule names, and where its mail goes), and `services/system/principals.py` reads only `is_active`.
  All four map 1:1 above.

### 2.2 Roles: `role_defs` (+ `users.role`) → `identity_roles`

**One to one:** `code` → `key`, `label` → `label`. `is_active = false` → retired (`active = false`): it grants
nothing, which matches today, since inactive roles are skipped.

**Has no home in the base:**
- `sort`. The base orders by label.
- `assignable_as_primary`, and the **primary role** itself. The base has no primary role, only
  `identity_user_roles`. So `users.role` becomes one more live `identity_user_roles` row, beside the rows from
  `user_roles`.
- Post singletons (0003). The base has no "one holder" rule. Only EPMS roles are posts, and §2.3 recommends not
  moving them, so nothing is lost for Sales.
- `role_permission_locks`. The base has no locked cell. A lock becomes a plain grant. The base's `system = true`
  keeps a role from being retired, not its keys from being cleared.

**Base has, with no source:** `description`, `system`, `is_default` and `zone`.
- `is_default` is false for all of them: today's new people get `requester`, which is EPMS's business.
- `zone` is None (anywhere) for all of them: there are no zones today (Q5).

**`system_admin`:** in the base nobody passes every check. The base's admin role holds keys like anyone else.
- Moving `system_admin` as a role with only its rows loses what it holds by the short-circuit: `sales.config` (no role
  grants it since 0031) and `sales.customer.read` (0028/0029 never granted it).
- So the import gives the moved admin role **every Sales key explicitly**, plus the base's own `identity.*` keys
  (users, roles, org units). Otherwise nobody can manage people after the move: the base refuses to leave a key that
  manages roles with no holder (R3, the lockout guard).
- Whether that role is today's `system_admin` under its own key, or the base's seeded admin role with today's
  holders, is Q3.

### 2.3 Role permissions and keys: `role_permissions` / `permission_defs` → `identity_role_permissions` + code

- **Keys are not rows in the base.** They are declared in code, and a key no module declares is denied and shown as
  unknown (`models.py` docstring).
- The 11 Sales keys come over with Sales' own definitions: Sales' `SalesPermissions` provider becomes its
  `ModuleDef` permissions. The two `included_in` keys, and every key being a child of `sales.read`, exist in the base
  in the same form (the base's `PermissionDefinitions` is Sales' own, ported). The labels and the tree map 1:1.
  `permission_defs.module` and `sort` have no home.
- **Grants** of `sales.*` keys map 1:1 to `identity_role_permissions` (`role_ref`, `permission_key`). They are new
  rows with history: `created_by` is the system actor, and `updated_by`/`updated_at` from today go into the reason
  text ("moved from identity-api; last changed by `<uuid>` at `<time>`").
- **Recommended scope: move only what Sales checks.**
  - Move the roles that hold a `sales.*` key (`sales_viewer`, `sales_operator`, `sales_finance`) plus the admin role
    (§2.2), and their `sales.*` grants.
  - Move all people (active and inactive). Inactive people are needed because Sales' history names them, and a
    deactivated person holds nothing in the base.
  - Move only the `identity_user_roles` rows for the moved roles.
  - EPMS, Finance, OA and the other keys and roles stay in identity-api: no base module declares them, so in the
    base they would only be unknown keys on screens.
- **Base has, with no source:** `identity_user_permissions` (direct keys), data rules and field levels. They start
  empty, and Sales' types opt in later (step 10's second half).
  - When Sales' types opt in, `DataRuleOptIn` seeds Read = All for the roles that hold the read key, so nobody loses
    rows.

### 2.4 Org units: `departments` → `identity_org_units` (optional)

**Maps 1:1, if moved:** `code` → `code` (unique, but `String(40)` against 50 today), `name` → `name`,
`is_active` → active. The units are flat: departments have no parent. `users.department_id` →
`identity_org_unit_members`. `supervisor_id` has no home: `OrgUnitManager` is "manages a unit", not "this person's
supervisor".

**Recommended: do not move departments in the first move.**
- Sales asks nothing of them today.
- A unit's roles are inherited by every member, so an org unit added without a plan changes nobody's keys, but it
  invites grants nobody designed.
- Units come when a Sales data rule needs them (Q6).

### 2.5 Zones

There is nothing to map: today has no network zones. The base's `Role.zone` and `DataRule.zones` start NULL (anywhere),
and the deployment's `NETWORK_ZONES` can stay unset. Choosing zones (for example, Sales Finance only from the
intranet) is a later decision (Q5).

### 2.6 External sign-in links

There is no source. The only rows are the ones §2.1 requires: one per person, with the base provider as issuer. A
later Entra or Google sign-in would add rows by an administrator's link, with a reason (P1.3 slice 4), never matched by
e-mail.

## 3. What must be cleaned first

Each item is a count, run read-only (§4). Any count above 0 on items 1, 2, 3, 6 or 7 stops the move until the people
named are fixed on EPMS's Users screen, not by the import.

1. **Shared addresses, any case.** base03's index refuses them, and the import's insert would fail on the second one.
   The fix is to give each person their own address, or to blank the address of one who must keep no mail (an
   inactive duplicate, say).
2. **Addresses with capitals or spaces** (`email <> lower(trim(email))`). These people cannot sign in today. Lowercase
   them, or decide they stay inactive.
3. **Blank addresses.** The base allows them, but the person then needs another login and cannot receive a password
   link (Q2).
4. **Addresses over 100 characters.** The login is `String(100)`. They would need another login.
5. **Hashes that are not bcrypt** (not `$2a$`/`$2b$`/`$2y$`, or not 60 characters). They cannot verify in the base.
   They are copied, and the person signs in only after an administrator's password link. List them, then decide.
6. **Primary roles that are unknown or retired** (`users.role` not in `role_defs`, or `is_active = false`), and
   additional-only roles held as primary (`identity-api/scripts/check_additional_only_primary.sql`).
7. **`user_roles` rows whose user is missing.** There is an FK today, but the outer join in `_post_conflict` allows for
   this, so check anyway.
8. **Blank `full_name`.** `display_name` needs text. Default to the address, and say so in the report.
9. **People still on the initial password** (`must_change_password` true, with `password_changed_at` NULL or equal to
   `created_at`). They move as they are, and the base asks them for a new one after the password. But anyone knowing
   the shared initial password can sign in as them on either system until they change it
   (`identity-provider.md` §1.2). Count them; Q7.
10. **If departments move: codes over 40 characters, and codes that differ only in case.**

## 4. The read-only count queries (for the user to approve, and to run)

They are SELECTs only, in a read-only transaction that ends in ROLLBACK. They print counts, never addresses or hashes.
Who runs them, and where, is the user's decision.
- Never from this dev machine's host shell: the host `.env` points at production.
- Run them in a disposable container, or with psql on the database server, as a read-only login if one exists.
- After the counts, the people behind a non-zero count are listed on the Users screen, not here.

```sql
BEGIN TRANSACTION READ ONLY;

-- 1. addresses shared by more than one person, any case (base03 refuses while > 0)
SELECT count(*) AS shared_addresses FROM (
  SELECT lower(trim(email)) FROM users WHERE email IS NOT NULL AND trim(email) <> ''
  GROUP BY lower(trim(email)) HAVING count(*) > 1) d;
-- … and how many people they cover, active or not
SELECT count(*) FILTER (WHERE is_active) AS active_people, count(*) FILTER (WHERE NOT is_active) AS inactive_people
FROM users WHERE lower(trim(email)) IN (
  SELECT lower(trim(email)) FROM users WHERE email IS NOT NULL AND trim(email) <> ''
  GROUP BY lower(trim(email)) HAVING count(*) > 1);

-- 2-4. addresses with capitals or spaces, blank, over 100 characters
SELECT count(*) FILTER (WHERE email <> lower(trim(email)))             AS not_lowercase,
       count(*) FILTER (WHERE email IS NULL OR trim(email) = '')        AS blank,
       count(*) FILTER (WHERE length(email) > 100)                      AS over_100
FROM users;

-- 5. hashes that are not 60-character bcrypt, and the costs in use
SELECT count(*) AS not_bcrypt FROM users
WHERE hashed_password !~ '^\$2[aby]\$[0-9]{2}\$' OR length(hashed_password) <> 60;
SELECT substring(hashed_password from '^\$2[aby]\$([0-9]{2})\$') AS cost, count(*) FROM users GROUP BY 1 ORDER BY 1;

-- 6. primary roles unknown or retired; additional-only roles held as primary
SELECT count(*) FILTER (WHERE rd.code IS NULL)                      AS primary_unknown,
       count(*) FILTER (WHERE rd.is_active = false)                 AS primary_retired,
       count(*) FILTER (WHERE rd.assignable_as_primary = false)     AS primary_additional_only
FROM users u LEFT JOIN role_defs rd ON rd.code = u.role;

-- 7. additional-role rows whose person is missing
SELECT count(*) AS orphan_user_roles FROM user_roles ur LEFT JOIN users u ON u.id = ur.user_id WHERE u.id IS NULL;

-- 8. blank names
SELECT count(*) AS blank_names FROM users WHERE full_name IS NULL OR trim(full_name) = '';

-- 9. people who never changed their first password, and expiry dates unknown
SELECT count(*) FILTER (WHERE must_change_password AND is_active) AS active_must_change,
       count(*) FILTER (WHERE password_changed_at IS NULL)        AS changed_at_unknown
FROM users;

-- what the move would carry: people, and who holds each Sales role (primary or additional)
SELECT count(*) FILTER (WHERE is_active) AS active, count(*) FILTER (WHERE NOT is_active) AS inactive FROM users;
SELECT r.code, count(DISTINCT h.user_id) AS holders FROM role_defs r
JOIN (SELECT id AS user_id, role AS code FROM users UNION ALL SELECT user_id, role_code FROM user_roles) h
  ON h.code = r.code
WHERE r.code IN ('sales_viewer', 'sales_operator', 'sales_finance', 'system_admin') GROUP BY r.code ORDER BY r.code;
SELECT role_code, permission_key FROM role_permissions WHERE permission_key LIKE 'sales.%'
UNION SELECT role_code, permission_key FROM role_permission_locks WHERE permission_key LIKE 'sales.%' ORDER BY 1, 2;

-- 10. only if departments move
SELECT count(*) FILTER (WHERE length(code) > 40) AS code_over_40,
       count(*) - count(DISTINCT lower(code))     AS codes_same_but_case
FROM departments;

ROLLBACK;
```

The `role_permissions` listing prints role codes and key names, not people. The holder counts print numbers only.

## 5. The tool: a repeatable one-way copy, then a cutover

**Rejected: the base reading identity-api's tables directly** (a view named `identity_users` over `users`).
- The base's identity is retire-only and audited, with int refs and FKs to `identity_users.user_id`: credentials,
  sessions, external identities, locks.
- A view gives no FK target, no history, and no `active` that the base can change ("Sign out everywhere" and
  deactivation write it).
- The base's gate SQL (`access.py KEY_SOURCES`) and the provider's `FIND_PERSON` join `identity_*` tables. Making
  them read `users`/`role_defs` would put identity-api's shape into the base, which is domain-free by rule.

**Rejected: one export and import, then done.**
- EPMS stays where people are created, renamed and deactivated for every other module (`identity-provider.md` §11:
  side by side until M3).
- After a single copy, a person deactivated in EPMS would keep signing into Sales.

**Recommended: a one-way sync, `identity-api` → base, that can run again and again, then a cutover for grants.**

- **Which migrations make the tables.** The base's chain (`uniops_base/identity/migrations`, version table
  `alembic_version_base`) stays separate from Sales' Alembic chain, per `docs/design/migrations.md` and ag's plan in
  `docs/design/sales-alembic-chains.md`. The provider's tables come from its own chain (`alembic_version_provider`).
  The sync writes rows only. It never creates a table or runs a revision.

- **What it is.** One command in the base's identity package, for example `identity sync-from-uniops --dry-run`. It
  runs in a container against the database it is given.
  - It reads `users`, `role_defs`, `user_roles`, `role_permissions` and `role_permission_locks`, and never writes
    them.
  - It writes `identity_*` through the base's services, as the system actor, with reason "moved from identity-api".
    So every row is audited and the security log says what happened.
  - The writes are keyed on `user_id` (people) and role `key`, so a second run changes only what differs.
  - `--dry-run` writes nothing and prints counts: to add, to change, to retire, refused (and why).
  - A refusal (any §3 item 1–3, 6–7) stops the whole run, changing nothing, like base03.
- **People, every run.**
  - New people are added, with credentials and the external identity row.
  - Name, address, active, `must_change` and the hash are updated, while EPMS still owns passwords: §11 M0's "copy
    runs again until M1".
  - From M1, passwords change only in the provider, and the sync stops copying credentials.
- **Deactivation, between runs.**
  - Sales on the base refuses an inactive person within the principal cache (30 s). That cache reads the base's
    `identity_users.active`, which is only as fresh as the last sync.
  - For the side-by-side window, Sales keeps the `PrincipalStatusProvider` it has today
    (`services/system/principals.py`, which reads EPMS's `users.is_active`, read only), combined with the base's
    `active`: either one inactive means refused. A deactivation in EPMS then stops Sales within 30 s, as today. This is
    the only direct read, and it ends at M3.
- **Sales grants: once, at the cutover.**
  - On the day, freeze changes to the Sales roles in Portal's Access Control (Q4) and run the sync with `--grants`.
  - From then on, Sales roles and holders are managed only on the base's screens, and Sales' gate reads the base.
  - identity-api's `sales.*` rows are left in place, unused, for rollback (§6). A later identity-api migration removes
    them once Sales has run on the base for a while.

## 6. Risks

- **Two places for one grant.** Between the cutover and the removal of the old rows, an administrator could tick a
  Sales key in Portal and see no effect. Mitigation: Portal's Access Control hides or greys the `sales` module from
  the cutover. That is a small Portal change, outside the base.
- **Losing the admin's implicit keys** (§2.2): `sales.config` and `sales.customer.read` reach `system_admin` today
  only by the short-circuit. The import must add them explicitly. A test: after a dry run against a copy, every
  holder of `system_admin` holds every Sales key in the base.
- **Losing the primary role** (§2.2): `packages/authz` counts `users.role` even when that role is retired, but
  `/me/permissions` does not. The import follows the `has_permission` rule Sales uses today.
  - A primary role that is retired is reported, not moved.
  - Who held a Sales role only as primary: none can, since the Sales roles are additional-only. But check §4 item 6.
- **Deactivation lag** if the direct `is_active` read in §5 is not built: up to the sync interval.
- **Password drift before M1**: a password changed in EPMS works on the base only after the next sync.
- **Case and duplicate addresses**: they stop the move (§3), and fixing them is people's work on a screen.
- **The initial password** (§3 item 9) stays a way in, on both systems, for people who never changed it.
- **Production data**: every run writes the production database's `identity_*` tables. Each run needs the user's
  approval, a backup first, and the dry run's counts.
  - The base's tables are new, so nothing EPMS uses is touched, and identity-api's tables are read only.
  - Rollback before the cutover: drop nothing, just do not point Sales at the base.
  - Rollback after the cutover: point Sales' gate back at `packages/authz`. Its rows are still there, but grants made
    on the base in between are lost.
- **One shared database**: the `identity_*` names do not clash with identity-api's tables (`users`, `role_defs`,
  `permission_defs`, `role_permissions`, `role_permission_locks`, `user_roles`, `sod_rules`, `audit_log`), by the
  listing of 0001–0031. They are created by the base's own migration chain, not by identity-api's or epms-api's.
- **Mirrors of `users` in five services** keep working: nothing about `users` changes.

## 7. Questions only the user can answer

- **Q1. Who is moved:** every person, active and inactive (recommended: Sales' history names inactive people), or
  only the people who hold a Sales role?
- **Q2. Login for a person with no address**, or one longer than 100 characters: `erp_person_code`, or a name an
  administrator gives? Or are they not moved until they have an address?
- **Q3. The admin role in the base:** today's `system_admin` holders get the base's seeded admin role with every
  Sales and `identity.*` key (recommended), or a role named `system_admin` is moved as it is? And should everyone who
  holds `system_admin` today really manage Sales people in the base?
- **Q4. The cutover day:** who freezes Sales roles in Portal, and is hiding the `sales` module in Portal's Access
  Control from that day acceptable?
- **Q5. Zones:** none at first (recommended), or should a role (for example, Sales Finance) count only from the
  intranet from day one?
- **Q6. Departments:** left out until a Sales data rule needs them (recommended), or moved now as flat org units?
- **Q7. People on the initial password:** move them as they are (they must choose a new password at the next
  sign-in), or send each a password link and stop the shared password from working for them?
- **Q8. The second step:** keep today's setting as it is (recommended), or decide now between `everyone` and
  `per_user`?
- **Q9. Approval to run §4's counts:** where (a container against production, or psql on the database server), and by
  whom?

## 8. Not checked

- No counts: §4 has not been run.
- Whether any hash was made outside passlib (for example, by a seed script with another library) is answered only by
  §4 item 5.
- feat/sales-menu-roles (`sales.operations.read`) is not on main. If it merges first, it adds one key and its grants
  to §2.3.
