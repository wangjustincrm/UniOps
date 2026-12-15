# P1.1b: identity administration (design note, no code yet)

Status: APPROVED 2026-12-15 with the answers in §0; §10 (network zones) added for review. Was: DRAFT, 2026-12-15. Branch `feat/base-demo`, on top of 1d1717fc (P1.1 + the no-escalation fix +
the base-ui identity layer).
Model: ABP's Identity module and permission management, plus ASP.NET Zero / Boilerplate's admin screens (default
role, user permissions, organization units, impersonation). Where we are stricter, that is said where it applies
and collected in §8.

What exists today (P1.1), and stays true:
- Tables: `identity_users`, `identity_roles`, `identity_user_roles`, `identity_role_permissions`.
- Grants are retire-only. A grant is never updated except to revoke it, and never deleted; granting again adds a
  new row; one live row per pair (a partial unique index).
- The gate: `BaseApp.check_permission` → `PermissionDefinitions.is_granted` (parent chain, `requires_feature`,
  external, unknown keys denied) → `identity.access.grants` (read per request).
- `GrantService` refuses self-changes and escalation (`user_role.self`, `user_role.escalation`,
  `role.permission_escalation`). "Holds" always means `authorization.may`, the real gate.

The six approved items:
1. A role dialog: properties, and a permission tree with search.
2. A Default role flag.
3. Permissions granted directly to a user.
4. A user dialog: info, roles, organization units.
5. Organization units.
6. User row actions: Permissions, Unlock, Login-as.

---

## 0. Decisions (the user, through the controller, 2026-12-15)

| Q | Answer | What changes below |
|---|---|---|
| Q1 Unlock | Deferred to P1.3 (the identity provider locks accounts). | No `locked_*` columns, no `identity.users.unlock`, no R13, no Unlock row action in P1.1b. |
| Q2 OU inheritance | Yes: a member gets the roles of the OU **and its ancestors**. | As proposed (§2, R8, R9). |
| Q3 Writes during Login-as | Full actions as the target, audited with both people, minus identity writes. | As proposed (R12). |
| Q4 Session length | 30 minutes, no extension. | As proposed. |
| Q5 PATCH | `PATCH {add, remove}`; the PUT is removed. | Built in slice 1. |
| Q6 Alembic | Deferred to the first adopter. | As proposed. |
| Q7 Sheets vs modals | RecordSheet with ABP's tabs. | As proposed. |
| Q8 Default role at creation | Always granted at creation; revoked later under R2 like any grant. | As proposed. |
| Q9 Who may Login-as | The seeded admin does **not** hold `identity.users.impersonate`; a separate "Impersonator" role carries it, granted by another admin (R1 already stops a self-grant). | Slice 4: the admin seed is "every key except impersonate", and the test that says so explains why. |

**R6 as built (slice 1), one deviation to confirm.** The base has no supported way to write a row as SYSTEM inside a
person's unit of work: `AuditTrail` stamps every row with the unit of work's actor, and adding an override would be an
audit-attribution bypass. So a default role is granted **by the person creating the user**, with the audit reason
`default role`. As R6 says, no escalation check applies: R5 proved that whoever made the role default held its keys.
The audit trail is truthful (that person's request caused the grant), and the reason says why. If "SYSTEM" is
required, the honest path is a SYSTEM unit of work after commit (outbox), which makes the grant eventual.

**Build order** (each slice its own commit and review): 1. Default role, user-direct grants with sources, the
PermissionEditor (role and user modes), the PATCH delta API. 2. Network zones (§10). 3. Organization units.
4. Login-as.

## 1. Tables and migrations

Every new grant-like table is retire-only, like today. It uses the `Revocable` + `Audited` mixins and has a partial
unique index on the live pair (`… WHERE revoked_at IS NULL`). The rows are the history.

| Table | Kind | Columns (beyond the mixins) | Notes |
|---|---|---|---|
| `identity_roles` | **changed** | `is_default bool not null default false` | Item 2. A retired role is never default. Setting it is a role update (versioned, audited). |
| `identity_user_permissions` | new, grant | `user_ref → identity_users.id`, `permission_key varchar(150)` | Item 3. Live unique on (`user_ref`, `permission_key`). |
| `identity_org_units` | new, record | `Record` (`record_type="identity.org_unit"`), `Hierarchical` (`parent_id`, `path`, `depth`), `Audited`, `Versioned`, `Deactivatable`; `code varchar(50)` unique and never changed; `name varchar(255)`; `description` | Item 5. Archived only when nothing active is below it (`tree.check_can_archive`). Moved with `tree.move`, which locks the whole tree. |
| `identity_org_unit_members` | new, grant | `org_unit_ref`, `user_ref` | Live unique on the pair. A person may be in several OUs (as in ABP). |
| `identity_org_unit_roles` | new, grant | `org_unit_ref`, `role_ref` | Live unique on the pair. |
| `identity_impersonations` | new, session log | `id uuid pk`, `actor_user_id`, `actor_name`, `target_user_id`, `target_name`, `reason text not null`, `started_at`, `expires_at`, `ended_at null`, `end_cause null` (`back` / `expired` / `rights_changed` / `target_inactive` / `actor_inactive`), `correlation_id` | Item 6. One insert at start and one update at end; never deleted. |
| `identity_users` | **changed**, if Unlock stays in scope (open question Q1) | `locked_at null`, `locked_by null`, `locked_by_name null`, `lock_reason null` | A locked person is refused like a deactivated one (`auth.user_locked`, 401) but keeps their grants. |
| base `audit_logs` (auditing) | **changed** | `impersonator_user_id uuid null`, `impersonator_name varchar(255) null` | Item 6. Every request made during a Login-as session carries both people. |

**How the tables ship.** The base has no Alembic today: the demo and the tests build `IdentityBase.metadata` with
`create_all` on a disposable database. In P1.1b:
- the demo keeps `create_all`, and `dev.sh` recreates its synthetic database;
- every change above is additive (new tables; new columns that are nullable or have a server default). So a
  future adopter's Alembic baseline is a plain `create_all` equivalent, with no data step. The only backfill is
  `is_default = false`, which the default gives.
- The Alembic baseline for the first real module (and the ≤32-character revision ids) is out of scope here. It is
  listed as open question Q6.

**New permission keys** (in `identity/permissions.py`; the seeded admin holds every key):

```
identity.users.read
├─ identity.users.manage
├─ identity.users.roles
├─ identity.users.permissions      grant / revoke a person's own keys, Reset              (new)
├─ identity.users.unlock           Unlock (Q1)                                            (new)
└─ identity.users.impersonate      Login-as; requires_feature=IDENTITY_IMPERSONATION      (new)
identity.roles.read
└─ identity.roles.manage           now also: the Default flag
identity.org_units.read                                                                   (new)
├─ identity.org_units.manage       create / rename / move / archive; the OU's roles        (new)
└─ identity.org_units.members      add / remove members                                    (new)
```

There is a new feature, `IDENTITY_IMPERSONATION` (`env_is_ceiling=True`, default off). The demo's environment turns
it on. Everywhere else, `identity.users.impersonate` is denied by the gate and hidden from the tree. That is what
"demo-only until the user says otherwise" means.

## 2. The gate: one place that composes the sources

Today `access.HELD_KEYS` reads one source. It becomes **one SQL statement, `KEY_SOURCES`**, in `identity/access.py`.
Each row is `(permission_key, source_kind, role_id, role_label, org_unit_id, org_unit_name)`, the UNION ALL of:

1. **direct**: live `identity_user_permissions` of the person;
2. **role**: live `identity_user_roles` → active role → live `identity_role_permissions`;
3. **org unit**: live `identity_org_unit_members` → the member's OU and its active ancestors (Q2), where every OU
   on that path is active → live `identity_org_unit_roles` → active role → live `identity_role_permissions`.

The whole statement is filtered on `identity_users.active` (and, with Q1, `locked_at IS NULL`).

Two functions read it, and nothing else computes keys:
- `held_keys(session, user_id)`: the distinct keys. This is what `grants()` uses, memoized per session as today.
  The gate is therefore **direct ∪ role ∪ OU-role**, and BaseApp's definitions (parent chain, features, unknown
  keys) still apply on top, unchanged.
- `key_sources(session, user_id)`: the rows grouped by key, for the screens ("from role Clerk", "via OU Toronto →
  role Clerk", "direct"). The screens only read it: no "holds" decision is ever made from it.

"Holds", for every no-escalation rule below, stays `authorization.may(uow, key)`, so it automatically includes all
three sources. No second calculation is added.

**Login-as** composes at actor resolution, not in the key SQL:
- the sign-in adapter resolves the real person, then (if a live session id is sent) the target;
- it returns `Actor(target…, impersonator_id, impersonator_name)`. `Actor` gains two optional frozen fields.

The gate then evaluates the **target's** keys, which is the point of Login-as. Three guards run per request, in
`identity.access.principal_*`:
- the session is live and not expired;
- the real person is still active and still holds `identity.users.impersonate`;
- the target's held keys are still a subset of the real person's held keys.

If any guard fails, the session is ended (`end_cause`), and the request is answered as the real person with a 409
`impersonation.ended`, so the UI drops the banner.

## 3. Rules (service side, each with its refusal code)

All refusals are 403 BusinessErrors with `details.keys` where keys are missing. Everything P1.1 already does is
unchanged.

| # | Rule | Code |
|---|---|---|
| R1 | Nobody changes their own roles, direct permissions or OU memberships, and nobody moves an OU whose subtree contains them. | `user_role.self`, `user_permission.self`, `org_unit.self` |
| R2 | Granting or revoking a role to a person needs every live key of the role (P1.1). | `user_role.escalation` |
| R3 | A key added to a role must be held; removing one is free (P1.1). | `role.permission_escalation` |
| R4 | Granting **or revoking** a person's direct key needs holding that key. Reset needs holding every direct key it revokes. Revoking is not free here (unlike R3) because it targets one person, as R2 does. | `user_permission.escalation` |
| R5 | Setting `is_default = true` needs every live key of the role. While a role is default, adding keys to it is still R3. Clearing the flag is free. A retired role cannot be default. | `role.default_escalation`, `role.retired` |
| R6 | A default role is granted on user creation by **SYSTEM**, with the audit reason "default role". No escalation check applies, because R5 already proved that someone who held those keys made the role default. | none |
| R7 | Assigning or removing a role on an OU needs every live key of the role (it grants to every member, now and later). | `org_unit_role.escalation` |
| R8 | Adding or removing an OU member needs every key the membership gives: the union of the live keys of the roles of that OU (and its ancestors, Q2). | `org_unit_member.escalation` |
| R9 | Moving an OU (with ancestor inheritance, Q2) needs every key of the roles that the move adds to or takes from its members (old ∆ new ancestors). | `org_unit.move_escalation` |
| R10 | A key whose feature is off is never "held" (the gate says so), so it can be removed but never added (R3/R4). On save, a role's or person's live key that is hidden because its feature is off is **kept**, not dropped (see the delta API in §4). | (R3/R4 codes) |
| R11 | Login-as needs: `identity.users.impersonate`; not yourself; an active, unlocked target; the target's held keys ⊆ yours; not already in a session; a reason. | `impersonation.self`, `impersonation.escalation` (details: keys), `impersonation.nested`, `impersonation.reason_required`, `user.inactive` |
| R12 | During a Login-as session, every identity write (users, roles, grants, OUs, unlock, another Login-as) is refused. Writes elsewhere are allowed as the target and audited with both people (Q3). The session ends at "Back to my account", at `expires_at` (30 min, Q4), or when a per-request guard fails (§2). | `impersonation.identity_write` |
| R13 | Unlock (if Q1 keeps it): needs `identity.users.unlock`, not yourself, and the target's keys ⊆ yours. Locking follows the same rule. | `user.lock_self`, `user.lock_escalation` |

Order of checks in each operation: the permission key (`@requires`), then lock the target row, then self, then
existence / retired / held, then escalation, then the write. This is the same order as P1.1, so the existing codes
do not change.

## 4. API (all under the app's prefix; each behind its key)

**Changed**
- `PUT /identity/roles/{id}/permissions {keys}` → **`PATCH /identity/roles/{id}/permissions {add: [], remove: []}`**.
  A delta, so keys the screen does not show (feature off, R10) are never dropped by a save. Escalation is checked
  on `add` only (R3). Pre-release, so the PUT is removed rather than kept (Q5). The demo, the base-ui client and the
  tests change with it.
- `GET /identity/permissions` now omits keys whose feature is off. Each node gains `held: bool`: whether the person
  asking holds it, which the editor uses to lock what they cannot give. `GrantService` gets the app's `feature_on`.
  BaseApp exposes it publicly, since today it is private.
- Role read/update gains `is_default`. User create grants the default roles (R6), and the response lists them.
- `GET /me` adds `impersonator: {user_id, name, session_id, expires_at} | null`.

**New**
- `GET /identity/users/{id}/permissions` → `{keys: [{key, label, direct_grant_id|null, sources: [{kind, role_id,
  role_label, org_unit_id?, org_unit_name?}]}], history: [direct grants]}`. Read with `identity.users.read`.
- `PATCH /identity/users/{id}/permissions {add, remove}` and `POST /identity/users/{id}/permissions/reset`. Key
  `identity.users.permissions`; rules R1, R4.
- `GET /identity/users/{id}/org-units`, `POST /identity/users/{id}/org-units {org_unit_id}`,
  `POST /identity/users/{id}/org-units/{grant_id}/revoke`. Key `identity.org_units.members`; rules R1, R8.
- Org units are a tree resource at `/identity/org-units`, using the base tree router (list, get, create, update,
  move, archive). Read with `identity.org_units.read`; write with `identity.org_units.manage`; R9 on move.
- OU roles: `GET/POST /identity/org-units/{id}/roles`, and `POST …/roles/{grant_id}/revoke` (R7).
- OU members: `GET/POST /identity/org-units/{id}/members`, and `POST …/members/{grant_id}/revoke` (R8, R1).
- `POST /identity/users/{id}/impersonate {reason}` → `{session_id, expires_at}` (R11).
  `POST /identity/impersonation/end` → ends the caller's session (`back`). The client sends the session id in one
  header (`X-Impersonation`) that the app's sign-in adapter reads. OIDC (P1.3) will move it into the token.
- `POST /identity/users/{id}/unlock`, plus `…/lock {reason}` (Q1).
- `GET /identity/impersonations` (list, read-only). Key `identity.users.impersonate`.

Every write is audited by the unit of work, as today. Login-as start and end also write a `SecurityEvent`
(`impersonation_started` / `impersonation_ended`, with both people and the reason).

## 5. Base-ui components and their gallery entries

They all live in `platform-ui/identity/` (the layer added in 1d1717fc: no shell, no router). The barrel stays
small.

| Export | What | Gallery |
|---|---|---|
| `UsersPage` (changed) | Record tabs: **Details · Roles (n) · Organization units (n) · Permissions**, then History. Row actions (⋯): **Permissions**, **Unlock** (Q1), **Login as**, each hidden without its key and disabled with the reason on your own row. | "Users and roles": existing sample, now with the new tabs and actions on the in-memory back end |
| `RolesPage` (changed) | Record tabs: **Properties** (label, description, Default) · **Permissions (n)** · History; Retire as today. | same section |
| `OrgUnitsPage` (new) | A `TreePage` of OUs. The node panel has tabs **Members (n)** and **Roles (n)**; Move and Archive use the tree's own actions. | new section "Organization units" |
| `PermissionEditor` (new; internal first) | The ABP permission dialog. Group tabs (a side list on wide screens, a Select on a phone); search over label and key; a parent/child checkbox tree (ticking a child ticks its parents, unticking a parent unticks its children); **Grant all permissions** and **Select all in this group**. Keys the editor's user does not hold (`held=false`) are shown locked with "you do not hold this", and the select-alls skip them. Feature-off keys are not shown at all. In user mode it takes `sources`: role and OU keys are ticked, locked and labelled "from Clerk" / "via Toronto → Clerk", and a **Reset to role permissions** button appears. It saves as `{add, remove}`. | shown through RolesPage and UsersPage. It becomes its own export and sample only if a module needs it alone (keeps the API swappable) |
| `ImpersonationBanner` (new) | "You are signed in as **Nia Nobody** (by Ava Admin) · ends 10:42 · **Back to my account**". It cannot be dismissed, uses a warning tone, and is read aloud once. It takes `me` and an `onEnd`. | new sample in "Users and roles" |
| `createIdentityClient` (changed) | Adds `userPermissions`, `setUserPermissions`, `resetUserPermissions`, the OU client and its member/role calls, `impersonate`, `endImpersonation`, `unlock`. | non-visual (lowercase: the gallery test does not list it) |
| `IDENTITY_ERRORS` (changed) | The new codes in §3, with `{keys}` where details carry keys. | non-visual |

Shell (the `shell/` layer, since identity may not be imported there): `AppShell` gains a generic `banner?:
ReactNode` slot above the header. The app passes `<ImpersonationBanner/>` when `/me` says it is impersonating.
`banner` is a prop, not an export, so the gallery needs no new entry; the "frame" sample shows it filled.

The record views stay `RecordSheet`s, not ABP's centred modals. This is the base's own rule ("a record detail is a
RecordSheet", enforced by ESLint). ABP's tabs map one-to-one onto the sheet's tabs. See Q7.

## 6. Tests (each denial has its admission beside it)

Backend (`base/backend/tests/test_identity*.py`), with the fixture people from P1.1 (ava admin; uma the lesser
admin; cal; nia) plus OUs "North" › "Toronto":

| Rule | Deny | Admit |
|---|---|---|
| Gate union | nia (no grants) has no `shop.read` | nia with a direct `shop.read` / a role / an OU role: each alone gives it (three admits) |
| Gate: parent chain over sources | direct `shop.operate` without `shop.read` gives nothing | `shop.read` from a role + `shop.operate` direct gives both |
| Gate: retired / archived / revoked source | a retired role, a revoked membership or an archived OU gives nothing | the live equivalent gives the key |
| Gate: inactive or locked person | deactivated or locked gives no keys | reactivated or unlocked gives them back on the next request |
| key_sources = held_keys | the set of `key_sources` keys equals `held_keys` (property test over the fixture) | none needed |
| R1 self | uma changes her own direct keys / OU membership; moves an OU containing her | ava does the same to uma |
| R4 direct | uma grants `shop.void` (not held); uma revokes cal's direct `shop.void`; uma resets someone whose direct keys she lacks | uma grants / revokes / resets `shop.read` |
| R5 default | uma sets Default on Clerk (lacks `shop.operate`) | ava sets it; clearing it as uma works |
| R6 default on create | a role that is not default is not given | a new user gets every default role, granted by SYSTEM with reason "default role" |
| R7 OU role | uma assigns Clerk to North | uma assigns Reader; ava assigns Clerk |
| R8 OU member | uma adds nia to North (which carries Clerk) | uma adds nia to an OU carrying Reader |
| R9 OU move | uma moves Toronto under an OU carrying Clerk | ava does it; uma moves it where the roles do not change |
| R10 feature off | adding a feature-off key is refused; the tree omits it | after a role is saved, its live feature-off key is still there; turning the feature on brings it back without a re-grant |
| R11 Login-as | self; a target with a key the actor lacks; nested; no reason; feature off (denied and hidden); a target that is inactive | ava logs in as cal: `/me` is cal with impersonator ava; the audit log rows carry both |
| R11 per-request guard | the target gains a key mid-session: the next request ends it (`rights_changed`); the session expires | a request before that still works as the target |
| R12 identity writes | while impersonating, granting a role or starting another session is refused | a contacts write works and is audited with both people; "Back" ends the session (`back`) |
| R13 Unlock (Q1) | self; a target stronger than the actor | ava unlocks cal: the next request works |
| API delta | `PATCH {add:[unknown]}` gives 422 | `PATCH {remove:[k]}` revokes only k; keys left untouched keep their grant row |

Web (`base/web`, vitest):
- the PermissionEditor: search, parent/child ticking, both select-alls skipping held=false keys, locked source
  rows with their labels, Reset, the `{add, remove}` it sends;
- own-row actions disabled with the reason (deny), and enabled on another person (admit);
- the banner shows and Back calls end;
- the new `IDENTITY_ERRORS` texts list the keys;
- the import rule and the guardrails stay green.

Gallery completeness covers the new visual exports. Demo backend: the seed (OUs North › Toronto, one default role)
and the browser probe extended by the Login-as banner.

## 7. Demo wiring

- The seed adds OUs North › Toronto, with ray in Toronto, a role "Contacts reader" marked default, and the
  impersonation feature on.
- `App.tsx` passes `banner`, and the person picker stays.
- The X-Demo-User sign-in adapter learns `X-Impersonation`.

Nothing demo-specific goes into base.

## 8. What is stricter than ABP / ASP.NET Zero

- **Self-changes**: ABP lets an admin change their own roles and permissions and move themselves between OUs. Here
  nobody changes their own (R1).
- **No escalation anywhere**: ABP checks only the management permission. Here every grant path checks that the
  actor holds the keys given: role keys, role grants and revokes, direct keys, the Default flag, OU roles, OU
  membership and OU moves (R2–R9). In ABP, anyone holding `Roles.ManagePermissions` can give anything, including to
  a role they hold.
- **Revoking a person's grant needs the same holding as granting it** (R2, R4). A lesser admin cannot strip a
  stronger one.
- **Feature-off keys** cannot be granted, and are kept rather than dropped on save (R10). ABP's UI hides them, but
  its API accepts them.
- **Retire-only history** for every grant table. ABP deletes rows from `AbpPermissionGrants`, `AbpUserRoles` and
  `AbpUserOrganizationUnits`.
- **Default roles**: making a role default needs its keys, and the automatic grant is recorded as SYSTEM with a
  reason. ABP sets the flag with role-manage alone.
- **Login-as**:
  - impossible against anyone holding a key the actor lacks, re-checked on every request;
  - a mandatory reason and a short expiry;
  - no nesting, and no identity writes while impersonating;
  - its own key behind an environment-ceiling feature (off unless the server allows it);
  - a session table with start and end, and both people on every audit log row;
  - a banner that cannot be dismissed.
  Zero allows impersonating any user of the tenant with the impersonation permission, and Login-as is a token
  swap with no per-request re-check.
- **Unknown keys deny** (as in ABP); a broken parent chain denies (fail closed).

## 9. Open questions for the user (answered: see §0)

- **Q1 Unlock**: the base has no passwords and no lockout. Sign-in is the demo picker now and OIDC in P1.3, where
  the identity provider locks accounts. The proposal is an admin lock / unlock in identity (`locked_at`,
  `auth.user_locked`), separate from Deactivate: locked keeps the person's grants and is temporary; deactivated is
  "left". Or defer Unlock to P1.3, with the provider's lockout?
- **Q2 OU inheritance**: does a member of Toronto get the roles assigned to North (its ancestors)? The proposal is
  yes (a role on a branch applies to everything under it, matching P1.2's "under this branch"). ABP gives only the
  roles of the OUs a person is directly in.
- **Q3 Writes during Login-as**: full actions as the target (as in Zero, audited with both people), or read-only
  "view as"? The proposal is full actions, minus identity writes (R12).
- **Q4 Session length**: 30 minutes, with no extension (start again)?
- **Q5**: replace `PUT …/permissions {keys}` with `PATCH {add, remove}`, with no compatibility path, since the base
  is pre-release?
- **Q6**: the Alembic baseline for identity, and who owns it, is left to the first real adopter (not in P1.1b)?
- **Q7 Sheets vs modals**: ABP's role and user dialogs are centred modals. The base rule is a RecordSheet with
  tabs. The proposal keeps sheets (same tabs as ABP). Is that what the user means by "modal"?
- **Q8 Default role at creation**: always granted (the proposal: "given automatically to every new user"), or shown
  pre-ticked on the New user form so the admin can untick it (ABP's UI)?
- **Q9 Who may Login-as**: the seeded admin holds every key, so with the feature on it can log in as anyone weaker.
  Should the seeded admin hold `identity.users.impersonate` by default, or only a separate role?


---

## 10. Network zones (NEW, 2026-12-15; for review before slice 2's code)

The requirement: some parts, systems or pages are usable **only from our intranet**. The design adds one more input to
the gate, which is the network the request comes from, and composes it where the gate already composes everything else.

### 10.1 Configuration: named zones, decided by entry point and address (as built in slice 2)

The controller's adjustment (2026-12-15): a zone is decided mainly by **which entry point** the request came through,
with the CIDR check as a second condition. `BaseApp(network=ZoneResolver(...))` (uniops_base/network.py), built by the
composition root from the environment. BaseApp uses only its `names` and `resolve(scope)`, so another resolver can take
its place.

- **Several independent zones** (`intranet`, `vpn`, ...). The VPN is not folded into the intranet; a role names one.
  A zone name is `[a-z][a-z0-9_]*`. Each `Zone` has:
  - `cidrs` (optional): the client's address is in one. From env
    `NETWORK_ZONES="intranet=10.10.0.0/16;office=10.10.20.0/24"`;
  - `ingress` (optional): the entry point the trusted edge stamps in **`X-Uniops-Ingress`** (e.g. `internal`). From env
    `NETWORK_ZONE_INGRESS`. The edge must **overwrite** the header, never append; a value given twice is unknown (no
    zone);
  - `require`: `all` (the default: every condition the zone has) or `any`. From env `NETWORK_ZONE_REQUIRE`.
  - A zone with CIDRs only is the simple mode (the demo, most tests).
- **`TRUSTED_PROXIES`**: the edge (the reverse proxy that terminates TLS). Empty means no proxy is trusted.
  `EDGE_ADDRESSES`: the router's inside address(es).
- **Headers from an untrusted peer**: X-Forwarded-For and X-Uniops-Ingress are ignored, logged as a warning (logger
  `uniops_base.network`) and kept with the request's audit row (`extra.network_ignored`). Base has no SecurityEvent
  producer; a module's refusal listener reads `uow.actor.network`.
- **Checked at start** (the app refuses to start, never guesses):
  - a bad name, a CIDR that does not parse, a zone with no condition, a bad entry-point name or `require`;
  - a zone named by code (a permission definition or a module) but not configured, when zones are configured. A role's
    zone is checked when it is saved (`role.zone_unknown`). No zones configured at all: a warning naming the keys held
    by nobody;
  - **the hairpin guard** (§10.3): a zone whose CIDRs contain a trusted proxy, an edge address, or a **Docker bridge /
    gateway range seen on the machine** (`observed_ranges`: inside a container, every route of its routing table; on a
    host, only the `docker*` / `br-*` interfaces, since the host's own LAN may be the intranet).
  - Consequence for N5: if the edge proxy sits inside the staff range (e.g. 10.10.0.0/16 holding the proxy), the
    intranet's CIDRs must be listed around it (the staff subnets), or the intranet given by `ingress` + subnets.
- A role's zone is set by its own endpoint, **`PATCH /identity/roles/{id}/zone`** (the generic Roles form has no
  access to the configuration). `GET /identity/network` lists the configured names (behind `identity.roles.read`).
  `RolePermissions.role_zone` carries it to the Permissions tab.
- `/me`'s `network` is `{ip, ingress, zones}`; `auth.network_zone` details are `{permission, zones, ip, ingress}`.
- Audit: `AuditLogInfo.network_zones` and the `AuditLogMixin.network_zones` column. Base and the demo have no
  request-log table using the mixin yet, so nothing is migrated.

### 10.2 Resolution: once per request, in one place

`uniops_base/network.py` holds `resolve(scope, config) -> RequestNetwork(ip: IPv4Address | IPv6Address | None,
zones: frozenset[str])`.

1. `peer` is the socket peer (`scope["client"]`).
2. If `peer` is a trusted proxy and `X-Forwarded-For` is present, walk the XFF list **right to left**, skipping entries
   that are themselves trusted proxies. The first untrusted entry is the client. If every entry is trusted, the
   leftmost is used.
3. Otherwise **XFF is ignored** and the client is `peer`. A spoofed header from an untrusted peer changes nothing.
4. IPv4-mapped IPv6 (`::ffff:10.10.1.5`) is read as IPv4.
5. **An IP that is missing or does not parse gives no zones**, so any zoned key fails closed.
6. `zones` is every configured zone whose CIDRs contain the IP.

It runs once, in the base's request middleware, which today sets the correlation id and the audit scope. The result
is kept for the request and **attached to the Actor**: `Actor.network: RequestNetwork | None`, a new optional frozen
field, which BaseApp's actor wrapper fills. The gate already receives the actor, so no other signature changes.
- `None`: an actor not from a request (a job, a test without a request). It has no zones and fails closed for zoned
  keys. SYSTEM never goes through grants anyway.
- The existing audit `client_ip()` trusts XFF from anyone and takes the leftmost entry, which is spoofable. It is
  replaced by this resolver's `ip`.

### 10.3 The NAT-hairpin risk (documented, and guarded)

An inside user who opens the **public** domain (66.102.68.69) is sent out to the router and back in. With source NAT
on the hairpin, the request reaches the edge from the **router's inside address**, not the user's.
- **Fails closed, but confusing:** if the router's address is not in `intranet`, inside users who use the public
  name are treated as outside.
- **Dangerous:** if someone "fixes" that by adding the router's address to `intranet`, **every outside request** that
  the router port-forwards with SNAT also arrives from that address, and **the whole internet counts as intranet**.

The guards:
- (a) the start-up check refuses a zone containing an `edge_addresses` entry or a trusted proxy;
- (b) inside users should resolve the public name to the inside address (split-horizon DNS), or the edge should be
  reached directly;
- (c) the edge is a trusted proxy and sets XFF from the real peer. The hairpin still rewrites the peer, so (b) is the
  real fix;
- (d) the "why missing" text (§10.6) shows the address the server saw, so an inside user who is refused can tell IT
  "the server saw 10.10.50.1". The text says "the router's address", not "you are outside".

### 10.4 Where a restriction attaches (each a floor, never a grant)

- **(a) A permission definition, in code:** `g.add("hr.salary.read", "...", zones=("intranet",))`. The key counts only
  when the request is in one of those zones. Like a feature, it applies **along the parent chain**: a child of an
  intranet-only key is intranet-only too.
- **(b) A module:** `ModuleDef(name="hr", ..., zones=("intranet",))` is a floor on **every key the module defines**.
  At start it is merged into each definition: the **intersection** when both name zones, because a floor only
  narrows.
- **(c) A role, set by the admin:** `identity_roles.zone varchar(50) null` ("this role counts only from: any |
  intranet"). The key a role gives counts only when the request is in that zone.
  - **R14:** changing a role's zone, **in either direction**, needs every live key of the role. Widening gives the
    keys to more places; narrowing takes them away from the people holding the role, as a revoke does.
  - Code `role.zone_escalation`; an unknown zone is 422 `role.zone_unknown`.
  - The rule is in the service, like R2–R9.
- **Direct grants** (`identity_user_permissions`) carry no zone of their own. The definition and module floors still
  apply. See open question N1.

### 10.5 The gate: the same single place

- **Sources and role zones:** `KEY_SOURCES` (§2) gains the role's `zone` column. `held_keys(session, user_id,
  zones)` keeps a role-sourced row only when `zone IS NULL OR zone = ANY(:zones)`. Direct rows always count. This is
  still one statement, and still the only place keys come from. A key granted through a role whose zone does not
  match simply does not count. If the same key also comes from an any-zone role or a direct grant, it still counts:
  the union.
- **Definition and module floors:** they go in `PermissionDefinitions.is_granted`, beside `requires_feature`, which
  is already the one place a definition's own conditions are checked. It gains `zones: frozenset[str]`, passed by
  `BaseApp.check_permission` from `actor.network`.
- **Memo:** the per-request grants memo is keyed by (user, zones). Zones are fixed for a request, so nothing else
  changes.
- **Everything follows automatically:**
  - services (`@requires`, `may`);
  - `GET /me` (its key list is computed with the request's zones, so the nav and pages follow);
  - the no-escalation rules: "holds" is `may`, so **a lesser admin outside the intranet cannot give intranet-only
    keys** (N4).

### 10.6 Saying why, not just 403

- **`/me`** adds `network: {zones: [...], ip: "…"}` and **`elsewhere: {key: [zones]}`**. These are keys the person
  is granted but that do not count from here, with the zones where they would count. One more read of
  `KEY_SOURCES` without the zone filter, compared with the definition floors. Computed only for `/me`, never in the
  gate.
- **The API:** when `authorize` refuses a key that the person would hold in another zone, the refusal is **403
  `auth.network_zone`** with `details: {permission, zones, ip}` instead of `auth.forbidden`. This is computed only on
  the refusal path (`explain`), so the gate stays a bool.
- **The UI:**
  - a ShellPage whose key is in `elsewhere` stays **in the nav, disabled, with "Available only from the intranet"**
    (N3);
  - its route shows that sentence and the address the server saw;
  - `IDENTITY_ERRORS` and the base's error words gain `auth.network_zone`: "Available only from {zones}. This
    connection came from {ip}."
  - ActionButtons whose key is zone-limited show the same reason when disabled (through `useCan` plus a
    `useWhyNot(key)` hook over `/me`'s `elsewhere`).
- **The admin screens:**
  - the Roles list and the Properties tab show and edit the zone (a Select: Any, then the configured zones);
  - the PermissionEditor shows a zone badge on keys whose definition has a floor;
  - the user's Permissions sources read "from Clerk (intranet only)";
  - the person's `/me` view in the header shows the current zone.

### 10.7 The P1.2 data-rule variable, and the audit

- **Data rules:** `RequestNetwork.zones` is exposed to the P1.2 rule engine as a variable, `{request.zones}`. A rule
  can say "rows of this kind only when `'intranet' in request.zones`". The engine reads it from the actor, like
  `{my_ou_tree}`.
- **Audit:**
  - `audit_logs.client_ip` becomes the resolved IP, not the spoofable leftmost XFF;
  - a new `audit_logs.network_zones` (text[]) column is added;
  - `SecurityEvent` carries `zones` in `detail`;
  - an `auth.network_zone` refusal is a security event like any refusal.

### 10.8 The demo: faking the client IP in dev only (as built in slice 2)

Placeholders only, set in `demo/dev.sh` and `demo/backend/scripts/test.sh` (`NETWORK_ZONES=intranet=10.10.0.0/16`).
The demo stays CIDR-only. The identity module has an `intranet` floor.

The demo's `DevSignIn` (already refused unless `DEMO_DEV_IDENTITY=1`) also honours **`X-Demo-Client-IP`**. It is
passed to the resolver as if it were the socket peer, so the trusted-proxy rules still apply. The header picker
"Network (demo)" offers "Intranet (10.10.1.5)", "Outside (203.0.113.9)" and "Real address (as the server sees it)" (no
header). **Nothing in base reads that header.** A test proves that the base resolver ignores it and that the demo app
refuses to start with it when `DEMO_DEV_IDENTITY` is not set.

**Dev only:** `dev.sh` trusts its whole docker network subnet as proxies (Vite forwards the browser's address with
`xfwd`). That setting must never be copied to production: there, `TRUSTED_PROXIES` names the edge proxy alone.

### 10.9 Tests (a deny and an admit for each)

| What | Deny | Admit |
|---|---|---|
| XFF from an untrusted peer | peer 203.0.113.9 sends `XFF: 10.10.1.5`: no intranet | peer 10.10.1.5 itself: intranet |
| XFF from a trusted proxy | proxy sends `XFF: 203.0.113.9`: outside | proxy sends `XFF: 10.10.1.5`: intranet |
| A chain of proxies | `XFF: 10.10.1.5, 203.0.113.9` via the proxy: the rightmost untrusted entry (203…) wins, outside | `XFF: 203.0.113.9, 10.10.1.5`: inside |
| An unknown or garbage IP | no client, `XFF: banana`, empty: no zones, a zoned key denied | a valid inside IP: admitted |
| IPv4-mapped IPv6 | none | `::ffff:10.10.1.5` is intranet |
| Definition floor | an intranet-only key from outside does not count (`/me`, API, `may`) | from inside it counts |
| Floor along the chain | the child of an intranet-only parent, from outside | from inside |
| Module floor | any key of an intranet module from outside | from inside |
| Role zone | a key only from an intranet role does not count outside | it counts inside; the same key from an any-zone role or a direct grant counts outside (union) |
| R14 | uma changes Clerk's zone (lacks `shop.operate`), in both directions | ava does |
| Unknown role zone | `zone: "moon"` gives 422 `role.zone_unknown` | `zone: "intranet"` gives 200 |
| No-escalation from outside | ava outside cannot give an intranet-only key (N4) | ava inside can |
| Why, in the API | outside: 403 `auth.network_zone` with zones and ip | a key never granted: still `auth.forbidden` (the codes stay apart) |
| Why, in `/me` | outside: the key is in `elsewhere` and not in `permissions` | inside: in `permissions`, not in `elsewhere` |
| Audit | an audit row has the resolved ip and zones, never the spoofed XFF | a trusted proxy's XFF is the recorded ip |
| Config | a bad CIDR, a zone holding a trusted proxy or edge address, or an unknown zone named by code all stop the start | a valid config starts |
| Not a request | a job actor (`network=None`) is denied a zoned key | it still gets an unzoned key through its grants |
| The demo fake | base ignores `X-Demo-Client-IP`; the demo without `DEMO_DEV_IDENTITY` refuses to start | the demo dev mode picks "outside" and the intranet page says why |

Web tests: the disabled nav item with its reason; the zone-refusal text with the ip; the role zone Select; the
"intranet only" source label.

### 10.10 Stricter than ABP

ABP has no network condition on permissions; IP restrictions there are middleware or per-tenant. Here:
- the network is part of the one gate, so the API, the pages, `/me` and the no-escalation rules all agree;
- forwarding headers are trusted only from configured proxies;
- unknown means no zone;
- changing a role's zone needs its keys;
- the hairpin misconfiguration is refused at start.

### 10.11 Open questions (network zones)

- **N1:** should a **direct** grant carry a zone too, or do only roles and definitions carry one? The proposal is
  roles and definitions only (keeps the person's dialog simple; give the person an intranet-only role instead).
- **N2:** may a role name **one** zone or a list? The proposal is one (Any or one name); a list later if needed.
- **N3:** zone-limited pages, outside: **shown disabled with the reason** (proposal), or hidden like a page the
  person may never open?
- **N4:** may someone outside the intranet **administer** intranet-only keys? The proposal is no, because "holds"
  means the gate, which includes the network. So an admin gives or takes intranet-only keys from the intranet.
- **N5:** the real values: the intranet CIDRs (10.10.0.0/16?), the VPN range, the edge proxy address(es) to trust,
  and the router's inside address for the hairpin guard. These go in the deployment's environment, never in code.
- **N6:** should `/me` and `auth.network_zone` show the IP the server saw? The proposal is yes (it is what makes the
  hairpin diagnosable). It is the person's own address.

## 11. As built in slice 3: organization units (2026-12-15)

Where the build differs from §1–§7, or adds to them:

- **Code**: `varchar(40)` (not 50), required, upper case, unique (`uq_identity_org_units_code`) and fixed after
  creation, through the tree API's `coded` rule (`tree.code_required`, `tree.duplicate`, `tree.code_fixed`). `kind` is
  a column fixed to `unit` (the tree API needs one).
- **The gate**: `KEY_SOURCES` gained the third branch of §2, with `role_zone` applied to OU rows exactly as to direct
  roles (one statement; `held_keys` == the editor's sources, tested).
- **R9** is computed at role level: the keys of the roles of (old ancestors, without the OU itself) Δ (the new parent's
  line). It is required even when the subtree has no members today (the roles reach every member added later).
- **Added: the archive guard.** Archiving or restoring an OU with live members in it needs every key its roles give
  (`org_unit.archive_escalation`), and R1 applies to archive too (`org_unit.self` when your own unit is in it).
- **Errors on add**: `org_unit.archived` (no members or roles on an archived OU), `org_unit_member.held`,
  `org_unit_member.revoked`, `org_unit_role.held`, `org_unit_role.revoked`.
- **UI**: an OU source shows its carrier unit ("from North → Clerk") in a person's Permissions tab. `TreePage` gained a
  `nodeDetail` slot (the Members / Roles tabs) and an "Add at the top level" form. A coded kind with any code (null
  choices) now gets a typed code input. The tree panel shows the server's own message, not `IDENTITY_ERRORS`. Moving an
  OU to the top level is not offered by the tree picker (the API allows it).
- **Demo**: Tom (not Ray) is the member in Toronto: North gives "Contacts reader". Ray's revoke tests rely on him
  losing `contacts.read`.

## 12. As built in slice 4: Login-as (2026-12-15)

Where the build differs from §1–§8, or adds to them:

- **Where the session is read**: not in each app's sign-in adapter but in identity, through a new BaseApp hook:
  `ModuleDef.actor_resolvers`. They run in `actor_here` after the sign-in and the network, so every route and `/me`
  see the same actor. Identity's resolver (`identity/impersonation.py`) reads `X-Impersonation`, so the demo's
  adapter is unchanged. P1.3 moves the session id into the token there.
- **The feature**: `ModuleDef.features` + `BaseApp(environ=)`. A feature a module defines is answered by the base's
  FeatureManager from the environment (`IDENTITY_IMPERSONATION=1|true|yes|on`), whatever the app's own `feature_on`
  says. Off: the key counts for nobody and is not in the tree. It is on in `demo/dev.sh` and the demo's `test.sh`
  only.
- **Per request**, all from the request's own network:
  - the session is live, the sender's own, and not expired;
  - the real person still holds `identity.users.impersonate`;
  - the target is active and holds no key the real person lacks (compared through the gate itself, keys as they
    count from here).
  - A failure ends the session (`expired` / `rights_changed` / `target_inactive`) and answers 409
    `impersonation.ended` with `details.cause`.
  - A header naming an unknown session, or someone else's, is the same 409 with `cause: unknown`, and ends nothing.
  - `actor_inactive` is never written: a deactivated person is refused at sign-in (401) before the session is read,
    and the session simply expires.
- **R12** is a path rule in the resolver: any non-GET under `{api_prefix}/identity/` except
  `/identity/impersonation/end`. So a Login-as started from inside a session is `impersonation.identity_write`, and
  `impersonation.nested` is the real person starting a second one while one is live.
- **Codes**:
  - `impersonation.reason_required` is 422;
  - `impersonation.self` and `.escalation` are 403;
  - `.nested` and `user.inactive` are 409.
- **Audit**: `AuditRecordMixin` (the entity trail) and `AuditLogMixin` (the request log) gained
  `impersonator_user_id` / `impersonator_name`. The trail fills them on every row of a session, and the request line
  carries `impersonator_user_id`. The demo's tables come from `create_all`: a fresh volume is needed.
- **SecurityEvent**: base has no store yet, so start and end are logged as `SecurityEvent`s on the
  `uniops_base.identity.security` logger (WARNING), beside the session row.
- **The seed**: Q9 is kept (the administrator lacks the key). Granting the Impersonator role needs every key of it
  (R2), and nobody else holds it, so no one could grant it through the screens. The demo seeds **Ivy Impersonator**
  (Administrator + Impersonator).
- **UI**:
  - `ImpersonationBanner` (a status band; Back to my account; no dismiss);
  - AppShell's `banner` slot, shown above every screen including no-access ones;
  - the Users row action **Log in as**, shown only when the app passes `onLoginAs`. It is disabled on your own row,
    on a deactivated person, and while you already act as someone;
  - the reason dialog (`LoginAsDialog`, internal);
  - the demo keeps the session per browser tab and forgets it on Back or on any `impersonation.ended` answer.
- **Slice-3 nits**:
  - the identity tables' Remove / Revoke buttons sit on the card's title row (`card: 'badge'`);
  - GrantHistory's last column is **Status** ("Live", or "Revoked <when> · <who>");
  - the tree API's rules carry `reviewable` (whether the model has `auto_created`), and TreePage offers "To review"
    only then, with a title saying what it lists;
  - a search for `auto_created=true` on a tree without that column now returns nothing. Before this fix it returned
    every node, which is why "To review" listed all the units.
