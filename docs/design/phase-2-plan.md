# Phase 2: what the base still lacks before Sales can move onto it (plan, r1)

Docs only. Read from `dev/amir` (ddb79f42a) with `git show` / `git ls-tree`; nothing in Sales was changed. Rule, as
in every note: the base is not weaker than the module it replaces, and keeps no Sales names.

## 1. Where we stand

- **`platform/`**: Sales' `app/platform/` is the base's origin. Every file in it is now in `uniops_base` (the last,
  `table_settings.py`, since 08d40067f). The base has since grown past it: identity, data rules, field access,
  network zones, units, Login-as and OIDC.
- **base-ui** has every Sales `platform-ui` file except the **chart kit** (`LineChart`, `StackedBarChart`,
  `ChartParts`, `DeltaBadge`, `chartKit`); the table settings parts came with 225902d4a. Sales' own `lib/session.ts`, `signOut.ts` and `usePermissions.ts` are
  replaced by the base's session module (P1.3).
- The rest of Sales' generic code sits **outside** `platform/`, in `integrations/`, `services/system/`,
  `services/config/`, `models/` and `scripts/`, mixed with Sales' own business code. That code is the list below.

## 2. The gaps

Built since r1 (2026-12-16): **10** security log (b2fb0ca69, 076a94955, b73b38db0), **12** table settings
(08d40067f, 225902d4a; the demo's Contacts 8dda3f678), **14** one-off scripts (a47bbdae8, `uniops_base/scripts.py`),
**15** help texts registry (57c1e236b, `uniops_base/help_texts.py`; Sales' own texts and next-step table stay in
Sales), **16** P1.3 slice 4 (p1-3 §15). Since r1 too: **1** migrations (2026-12-18, `docs/design/migrations.md`).
The table below is r1 as written.

Size: **S** ≈ a day with tests; **M** ≈ 2–4 days; **L** ≈ a week or more. "VMS note" = covered by an existing note:
(a) `public-routes.md`, (b) `notification-rules.md`, (c) `qr-one-time-tokens.md`.

| # | Gap | In Sales today | Size | VMS note |
|---|---|---|---|---|
| 1 | **[built: f4995f24a]** **Migrations.** The base builds its tables with `create_all`; Sales runs 40 Alembic revisions on live data. The base needs its own version chain beside each module's, and a way to adopt tables that already exist. | `alembic/versions` (40) | L | — |
| 2 | **[built]** **E-mail sender** (`uniops_base/email.py`; the demo keeps its dev outbox): the protocol, SMTP, a fake for tests, the outbound guard's summaries. | `integrations/email.py` (164) | S | (b) slice 1 |
| 3 | **Notification rules + history + test send** | `services/config/notifications.py` (334), `domain/notifications.py` (69) | M | (b) slices 1–2 |
| 4 | **Tasks**: one open task per problem and record, "My tasks". Sales writes EPMS's shared `tasks` table. | `services/system/problems.py` (143), `integrations/epms_tasks.py` (175) | M | (b) slice 3 (Q2) |
| 5 | **Connections**: an outside system's settings, a secret by reference (name only, never the value), a per-connection schedule (every N minutes, paused, a window), a test button. The base's `jobs.py` already does single flight per scope. | `services/config/connections.py` (352), `domain/connections.py` (88), `domain/schedule.py` (88) | M | — |
| 6 | **[built: 26b7326a3; wired into connections by connections.md]** **SFTP gateway**: the protocol, asyncssh, an in-memory fake, the read/guarded lists. | `integrations/sftp.py` (331) | M | — |
| 7 | **File register and run log**: every file in or out, with its runs and outcome, the record it belongs to (once), "read again" / "ignore"; a step log (`what happened, enough to find the cause`). Generic once X12 is taken out. | `models/documents.py` (140), `services/system/operations.py` (343), `oplog.py`, `document_actions.py`, `doc_links.py` | L | — |
| 8 | **Record files (attachments)**: upload, list and open a record's files, with history; the web `Attachments` and `RecordFilesTable`. The base has only `files.py` (upload limit, `FileResult`). | `services/system/record_files.py` (268), web `features/common/files/` | M | — |
| 9 | **PDF documents**: the shared layout (header with logo, cards, tables that fit, totals, "Page n of m"), CJK text with an embedded TrueType subset, every value escaped. | `services/invoicing/pdf_layout.py`, `integrations/branding.py` (39) | M | (c) Q3 points here, later |
| 10 | **[built: b2fb0ca69, 076a94955, b73b38db0]** **Security log**: every 403 and every data filter turned off, written in a session of its own; at start-up, the switches and the *names* of the secret variables set. | `services/system/security_log.py` (106) | S | — |
| 11 | **Health page**: background jobs, outbox backlog, the data filter's WARN counts (the counter is already in the base), log levels (already in the base). Sales' order dashboard part stays in Sales. | `services/system/health.py` (322, part) | M | — |
| 12 | **[built: 08d40067f, 225902d4a, 8dda3f678]** **Table settings**: which rows are "in progress" and live polling of a list while they are on screen. | `platform/table_settings.py` (336) + 4 web files | S | — |
| 13 | **[built: 321ffebd7, 194f46f93, 081ebbed1, 1b398f4eb]** **Charts and measures**: the chart kit (line, stacked bar, delta badge) and a one-level roll-up over a tree. Needed by any Home dashboard (and by the user's ask for workflow / chart components). | web `primitives/*Chart*`, `services/system/rollup.py` (137) | M | — |
| 14 | **[built: a47bbdae8]** **One-off scripts**: a dry run unless `--apply`, no SQL echoed, one shared start-up. | `scripts/base.py` (80) | S | — |
| 15 | **[built: 57c1e236b]** **Words and status help as data**: a glossary and per-status explanations read by the help panel. base-ui already has `help/`; the base lacks the server-side registry. | `domain/glossary.py` (72), `domain/status_help.py` (211) | S | — |
| 16 | **[built: p1-3 §15]** **P1.3 slice 4, admin**: a person's external identities (link, unlink, history) and live sessions ("Sign out everywhere"). Planned in p1-3 §10, not built. | identity-api today | M | — |
| 17 | **Where people live.** Sales reads EPMS's shared `users` table (owned by epms-api); the base has its own identity tables. Sales cannot move until this is decided (§5 Q1). | `integrations/epms_users.py` (48), `services/system/principals.py` | ? | — |

Not gaps (Sales business, stays in Sales): EDI X12 and its files, partners, carriers, orders, shipments, invoicing,
payments and gateways (Shopify, Authorize.Net, PayPal), stock, the shadow run, the customer and geography trees (the
base's `tree_api` already serves them).

Needed by VMS, not by Sales: (a) public routes, (c) QR and one-time tokens.

## 3. "Later" rows of the feature checklist that would block Sales

| Row | Blocks Sales? |
|---|---|
| Alembic migrations (first adopter) | **Yes**: gap 1. |
| Field access: record files and refs gated by level; totals over a hidden money field | **Yes, once** gap 8 (files) and gap 13 (totals) come in: Sales masks customer fields and totals money on its Home page. Build them with those gaps. |
| L3: masked-but-visible rows | **Maybe**: Sales' customer reveal masks fields, not rows. Check when Customers moves. |
| Unlock in the provider; Role screen Compare/Clone; matrix filters; narrow layout polish; UX review items; L1, L4; the listed limits | No. |

## Demo v1 (the user's "go ahead", 2026-12-18; not a push approval)

The base and the demo stay apart from Sales until this is done; Sales adopts the base after it (sales-on-base.md).
Each item is reviewed and checked in a browser.

- Migrations (gap 1, built: f4995f24a, e8a68e94f) and `REQUIRE_VERSIONS` (a chain whose migrations never ran refuses
  to start).
- Gaps 2–9 and 11: e-mail, notification rules, tasks, connections, SFTP, file register and run log with Health,
  record files (with the field-access row for files), PDF.
- When a person's e-mail address changes, mail the old address (a mail kind of its own).
- Totals over a hidden money field, with the charts and totals work.
- **Workflow** (workflow.md) with the rule and workflow components (components.md): CriteriaEditor (one editor for
  data access, notification rules and transitions), RuleSentence (generated, server and web tested against each
  other), FlowDiagram (React Flow) beside FlowList, RecordStatus, StatusHistory, the Workflow admin page, and a
  Contacts workflow in the demo (the user, 2026-12-18).
- Notification rules (gap 3) include the condition-scoped rules of notification-rules.md.

Order: the components (components.md §6) first, then gap 3, then gaps 4–9 and 11.

Out of v1: gap 17 (EPMS users), P1.3 slice 6, VMS, charts on ECharts.

Parity notes, the same in Sales (kept as they are, to look at together later): with a mouse, pointing expands a column
header, so a click on a collapsed mark acts at once (the "only expands" rule is a touch tap's); a searched column's
"Edit search" mark is a second Tab stop in its header.

## 4. Proposed order

1. **Decide Q1 (people) and Q2 (migrations)**: no code before.
2. **Gap 1, migrations**: every later step adds tables.
3. **Gaps 2–4, note (b)**: e-mail, rules, tasks. VMS needs them too, so one build serves both.
4. **Gaps 5–6**: connections and SFTP; then **gap 7**, the file register and run log, with **gap 11** (Health) on
   top.
5. **Gap 8**, record files, with the field-access row for files.
6. **Gap 9**, PDF.
7. **Small batch**: gaps 10, 12, 14, 15.
8. **Gap 13**, charts and measures, with the field-access row for totals.
9. **Gap 16** whenever an administrator needs it; it does not block Sales.

VMS notes (a) and (c) are independent of this list and can run beside steps 2–4 in whatever order the user gives.

## 5. Questions for the user (my recommendation first)

- **Q1. Where do people live when Sales moves?** **The base's identity, fed from the provider (Dex/OIDC)**, with a
  one-time import of the EPMS users Sales names (rules, task owners). Keeping EPMS's table would leave the base's
  roles, units and data rules without the people they apply to.
- **Q2. Migrations.** **Alembic: one chain for the base's tables and one per module**, each with its own version
  table; a first revision that adopts tables already present instead of creating them.
- **Q3. Tasks.** **The base's own task table** (as note (b) Q2), with a sink so Sales can keep EPMS's inbox until
  people look in one place.
- **Q4. Order against VMS.** **VMS first for (a)–(c)**, as agreed, then this list from step 2; or this list first if
  Sales is the priority.
- **Q5. Charts.** **Port Sales' own chart kit** (small, already styled, no new dependency) rather than add a chart
  library.
- **Q6. P1.3 admin (gap 16)** now, or when an administrator first needs it? **When needed.**
