# Demo base: feature checklist

Branch `feat/base-demo` (worktree `/srv/uniops/uniops-base-demo`). One row per feature. **Status** is one of: built,
in progress, next, queued (agreed, not started) or later (deferred, no date). **Where** names the design note and
section, or the commits when no note exists. Updated 2026-12-17.

Notes: `p1-1b` = `p1-1b-identity-admin.md`, `p1-2` = `p1-2-data-rules.md`, `p1-4` = `p1-4-field-access.md`,
`ux` = `role-management-ux.md`, `p1-3` = `p1-3-oidc.md`, `idp` = `identity-provider.md`.

## Done and next

| Row | Status | Where |
|---|---|---|
| P0: the base extracted from Sales (`uniops_base`, base-ui), BaseApp and ModuleDef, the demo app with Contacts, AppShell, the component gallery, the ESLint preset | built | commits cf65fb19..fbea9af6 (no note) |
| P1.1: identity: users, roles, retire-only grants with history, one gate, no self-escalation; identity screens in base-ui | built | commits 3b17ba02, 0a5ae13b, 1d1717fc (no note) |
| P1.1b slice 1: Default role, a person's direct permissions, the permission editor, PATCH deltas | built | p1-1b §0–§9 |
| P1.1b slice 2: network zones (a key, a module or a role counts only from a zone) | built | p1-1b §10 |
| P1.1b slice 3: organization units | built | p1-1b §11 |
| P1.1b slice 4: Login-as | built | p1-1b §12 |
| Role screen UX, option C (the matrix, side panel, change bar, one save) | built | ux §6, §7 |
| UX round 1 (disabled reasons on hover/focus/tap, sticky and narrow tabs, condition line) | built | ux §7 |
| UX round 2 (linked keys name every box, action previews inside the holder's View, `/allowed`, read-only forms as text) | built | ux §7 |
| P1.2 slice 1: data access engine and Read | built | p1-2 §18 |
| P1.2 slice 2: Edit, Delete and Export rows, state fields, row checks on grants and Login-as | built | p1-2 §19 |
| P1.2 slice 3: one-hop relations, rule windows and zones, export cap, several blocks, rows on a unit move | built | p1-2 §20 |
| P1.2 slice 4: Manager grant, unit attributes, explainer, a person's action rows | built | p1-2 §21 |
| P1.4 slice 1: field access engine, read enforcement, admin API, Login-as | built | p1-4 §11 |
| P1.4 slice 2: field writes, `/allowed` fields, forms and lists, views | built | p1-4 §12 |
| P1.4 slice 3: Fields side panel, person fields, explainer field answer, builder leaves out hidden fields | built | p1-4 §13 |
| P1.3: OIDC login with Dex — slice 1 (server sign-in in the base) | done | p1-3 §12 |
| P1.3 slices 2–3: Dex in the demo, the page | done | p1-3 §13, §14 |
| P1.3 slice 4: admin (a person's sign-in accounts and sessions, Sign out everywhere) | built | p1-3 §15 |
| Dex dropped (the user, 2026-12-17): the demo signs in with its dev header again until the provider exists | built | commit ae1f5afc9 |
| Charts on ECharts behind the same components (StackedBarChart, LineChart, DeltaBadge, RollupChart), plus PieChart, Gauge and a zoom on long lines | later (the user, 2026-12-17) | the parked work is on local branch `wip/echarts` (03dfa8cac) |
| UniOps as its own OpenID provider, slice 1 (the protocol core, password only): the demo signs in through it, https again (`dev.sh up --header` keeps the dev header) | built; the conformance run is reported in idp §15.4 (suite patched to send PKCE S256; not certification-valid) | idp §15; commits d6484077b, 0f6b63d85, 6f19ee907, 88c4718c3, c995d582f, 95c40ffbd, 2df4d4a15, 7a7afa43b, 34dd91965 |
| Provider slices 2–6: second step and lockout with Unlock, signing out everywhere, reset links, key rotation, the bridge for today's modules | queued | idp §13 |
| Phase 2 gap 10: the security log (refusals, a data filter turned off, the start-up switches and secret names; `uniops_base/security_log.py`, the demo's `demo_security_log`, append-only) | built | phase-2-plan §2 row 10; module docstring |
| Phase 2 gap 12: table settings ("in progress" rows, live polling; `uniops_base/table_settings.py`, base-ui `TableSettingsDialog` / `useLiveInterval`); the demo's Contacts keeps saved views and table settings | built | commits 08d40067f, 225902d4a, 8dda3f678 |
| Phase 2 gap 14: one-off scripts base (dry run unless `--apply`, no SQL echoed; `uniops_base/scripts.py`) | built | commit a47bbdae8 |
| Phase 2 gap 15: help texts registry on the server (`GET /help/texts`, sections by key; `uniops_base/help_texts.py`) | built | commit 57c1e236b |
| Security read 2026-12-16: sign-in admin judged across every zone, a request's parameters withheld when its changes are hidden | built | commits c98d9c86b, 88c6800a2; p1-3 §15, audit-log §9 |
| UX round 5: filter values in words (Yes / No, dates), the security sheet, Person = who did it, flags in table settings | built | commits a9df8b53f, a36794ab8, 79feb5d2e |

## Queued: for VMS, the first pilot module to move onto the base

From vms-co, with the user's OK on 2026-12-16. Not designed yet: each gets its own note before code.

| Row | Status | Where |
|---|---|---|
| (a) Public (anonymous) routes and pages. An explicit public marker per route on ModuleDef. The gate skips the principal but keeps audit and correlation. A per-IP rate limit: a bounded, expiring map; X-Forwarded-For trusted only from `TRUSTED_PROXIES`. The actor is anonymous/system in audit and `created_by`. No personal data in public reads. A base-ui public shell outside AppShell that sends no token. | note r1 | public-routes.md |
| (b) Notification rules with a scope. The Sales NotificationRule shape: event_type; channel EMAIL / TASK / BOTH; users plus external addresses; test send; history; outbox. An optional scope condition reusing the P1.2 engine (e.g. zone = Laboratory). Dynamic recipients from the record (Host, Host's manager). User text escaped in HTML; no user text in subjects. | note r1 | notification-rules.md |
| (c) QR codes. A base-ui QR render (poster, PDF) and a scan helper (reference: `vms/src/components/QrScanner.tsx`). A server one-time token: random, stored as sha256, single-use or expiring. | note r1 | qr-one-time-tokens.md |

## Later: deferred items and known limits

| Row | Status | Where |
|---|---|---|
| Unlock (Q1): reopened by the provider: lock columns on `identity_credentials`, `identity.users.unlock`, R13, an Unlock row action | queued (provider slice 2) | p1-1b §0 Q1; idp §5.3 |
| Alembic migrations (the base uses create_all) | later (first adopter) | p1-1b §0 Q6 |
| Role screen: Compare, Copy from and Clone (the clone API exists); "View as" | later | ux §7 (§3.4, §3.7) |
| Filters over the matrix (search, only given, only conditional, locked, changed) | later | ux §7 (§3.3) |
| The narrow layout's polish (cards below 900 px, not tuned) | later | ux §7 |
| First UX review: M1 (role pickers mark what you can't give; refusals inline), M2 (a reason on every access change), M4 (unit screen: inherited roles and scopes, "+ Add unit", first level open, labelled badge, history heading), M5 (row actions with text; "Permissions" → "Access"), M6 (a person's default tab is Access; direct keys behind "Advanced"), M7 (per-key zone vs the role's zone), M9 (a role's Members tab; the holders API exists), M9b (a Roles column on Users), L2 (value suggestions, a more clickable chip), L5 (a role's key from its name), H1 (roles through units on a person's Roles tab) | later | ux §7 |
| Login-as: H5 (the banner on every tab, "End that session"), M3 (where Login-as lands) | done | ux §7 |
| Second UX review: M4, M7, L1, L2, L3, L6, L8, L9 | later | ux §7 |
| L1: per-record sharing exceptions | later | p1-2 §12 |
| L3: masked-but-visible rows; with it, field levels per row block (P1.4 Q3) | later | p1-2 §12; p1-4 §10 Q3 |
| L4: typed person attributes (`me.attr.<name>`) | later | p1-2 §12 |
| `under` and related-record atoms bound as id lists per unit of work, not subqueries (a very large tree or related type would want the subquery) | later (limit) | p1-2 §18 dev. 1, §20 dev. 1 |
| `var` nodes (a condition on the request alone) refused until a slice needs them | later (limit) | p1-2 §18 dev. 5 |
| A separate delete key per type (Delete counts from the write key) | later (limit) | p1-2 §19 dev. 1 |
| Unit attributes: tree, text and enum only (no number or date) | later (limit) | p1-2 §21 dev. 3 |
| Field access: `derived_from` for computed columns; record files and refs gated by level; totals over a hidden money field; custom `Resource.detail` schemas | later | p1-4 §11 limit 5 |
| Audit log slice 1: storage (SQL store, append-only triggers), keys, Requests list + detail, base-ui page, demo menu | done | audit-log §6 |
| Audit log slice 2: Changes tab (row access by record type and data scope, parts follow their root, field access, record links and titles) | done | audit-log §7 |
| Audit log slice 3: export (`audit.export`, Changes as seen, always logged), help texts, record states in words | done | audit-log §8 |
| Uniqueness oracle (`email_taken` reveals a hidden value) | later (accepted limit) | p1-4 §4, §10 Q9 |
| A record action's dry run says "done" for a record the run then refuses on a field | later (limit) | p1-4 §12 |
| Gated fields in saved views only mark the view stale (not trimmed outside field access) | later (limit) | p1-4 §12 |
| A level "excluded from export only" | later (only if a real case comes) | p1-4 §10 Q4 |

## UX round 3 (2026-12-16): fixed, and later

Fixed in the round's commit: H1 (row refusals in the person's words), M1 (Import says up front what cannot be set;
its row errors name the role), M2 (the full export in labels and a superset of "Visible columns", the row version last as "Row version (do not
edit)"; the import reads labels back, ignores the read-only columns and still refuses a row changed since the
export; the menu says "Visible columns" files cannot be so checked), M3 (a role's
Fields panel says what it yields without the Edit key), M4 (Masked in the help only when offered), M5 (the explainer
names the unit that gives the role on a refusal), M6 (the explainer's network line, the cheap wording), L1 (no
required marks on read-only fields), L2 (a record without the write key says why).

| Row | Status | Where |
|---|---|---|
| M7: a read-only PersonAccess without the editable matrix chrome (plain ✓ / — marks, the source on hover, focus or tap) | done | UX round 3 |
| L3: the explainer's doubled wording "None: gives no rows" (now "Contacts editor gives no rows to delete") | done | UX round 3 |
| L4: the Fields button placed under its entity (in the entity's row) | done | UX round 3 |
| L5: labels wrap when the side panel is open (a minimum label width; the grid scrolls) | done | UX round 3 |
| L6: a manager hint, and "Status Live" (now "Active") | done | UX round 3 |
| L7: "No grants yet" should say "No history yet" | done | UX round 3 |
| L8: a shorter explainer intro | done | UX round 3 |
| L9, L10: the security-row indent and the repeated dashes (repeats from 12-15; one "—" per key row) | done | UX round 3 |
| M6 in full: a network chooser in the explainer ("Connects from": your network now, a zone, or outside every zone) | done | UX round 3 |
| H2, M1, M2, M5 and M7 from the 12-15 review | recheck | ux §7 |

## UX round 4 (whole-demo review at 00059405)

| Row | Status | Where |
|---|---|---|
| H1: the search names what it looks in (chip, hint, from `/meta` `search_fields` and `search_whole`); City and the owner's name searched (`search_related`, a label reached through a key); nothing found names what is not searched, with "Search a field" | done | UX round 4 |
| H2: import errors in people's words by the column's label ("Row 2: Name is missing", "Email is not a valid address (name@company.com)"; `uniops_base/human_errors.py`) | done | UX round 4 |
| H2 for the form's server errors: a body field's 422 message in words ("Price is not a number"), pydantic's text kept as `detail`; other 422s unchanged | done | UX round 4 |
| M1: Home lists the pages one may open (NavCards, from the menu); the keys behind "Details (for admins)" | done | UX round 4 |
| M2: the record in the URL (ShellPage `record`: /contacts/:id is the list's own tab; open, prev / next and close change it; a reload or a link opens it); an unknown address or an unreadable id says "Not found, or you cannot see this" | done | UX round 4 |
| M2 / M4 in a real browser (reload keeps the record; Tab and the arrows): checked by the coordinator on :5199 and :5198 at 5428c4fa | done | UX round 4 |
| M3: offline: a refresh stops, the status row says "You're offline. Showing what was loaded at <time>.", and reads again on reconnect (useRefresh) | done | UX round 4 |
| M4: the list's rows one Tab stop (a roving tabindex): arrows, Home, End; Enter opens | done | UX round 4 |
| M5: an empty required field says "Enter a …", a wrong value keeps the schema's message (SchemaForm, generic) | done | UX round 4 |
| M6: a bulk action in the demo: "Set city" for editors (CrudPage `actions`); each contact judged by its own rules | done | UX round 4 |
| L1: Copy says "Copied" (a live region), or "Could not copy" | done | UX round 4 |
| L2: the export hint is plain text: "Planning to edit and import back? Use All fields." | done | UX round 4 |
| L3: the Components gallery for administrators only | done | UX round 4 |
| L4: a required field's name is its label (the "*" is aria-hidden; the control has aria-required) | done | UX round 4 |
| L5: "Per page:" darkened to neutral-600 (a wrapper over the shell's pager) | done | UX round 4 |
| L6: the first visit says "UniOps Base demo: choose who you are to try it." | done | UX round 4 |
| L7: export headers use the list's labels ("Owner", "Unit") | done | UX round 4 |
