# Platform structure — decisions (discussed with the user, group by group)

Source analysis: STRUCTURE_compare (backups-amir/STRUCTURE_compare_20261203.md), PRD: zoho-reference/Python_Enterprise_Platform_PRD_V2.md.
Rule: no code before a group is agreed. Phases: A pure move · B refactors · C PRD conflicts · D new classes (user picks).

## Group 1 — kernel, access, auditing (agreed 2026-12-03)
- Package name stays `platform`.
- `data_filter` and `record_access` live in `access/` (who may see what); `events/` is its own package (events, record_events).
- Errors (`BusinessError`, `NotFound`, `InvalidInput`) stay in kernel; the HTTP body becomes RFC 9457 (type, title, status, detail, instance, code, correlation_id, errors[]); the handler moves to `http/`.
- `configure`/`*Options`/`use_*` setters → one `PlatformConfig` given to `install()`; no Toronto default in the base.
- `Clock` stays; add a locale beside the zone.
- `Actor` stays; add an actor kind for service identities.
- `Quantity`/`Money` stay; drop the `to_ea` alias from the base.
- `authorize`/`PermissionChecker` stay; every denial of a privileged operation writes a security event.
- `PermissionDefinitions` stays; add an idempotent sync of keys to identity (today a hand-written migration).
- Auditing (scope, store, middleware, contributors) stays; add retention/pruning and export; the generic part of the audit viewer moves from Sales into `auditing/api.py`.
- `sensitive` splits into declare / masking / restore; add a field classification catalogue.

## Group 2 — records, data, unit of work, events, data filter (agreed 2026-12-03)
- Primary keys: NOT a platform decision. The base classes stay key-agnostic (int / str / uuid, as `RecordType.id_type` already allows); each entity chooses its key in its own design. Tests cover all three kinds.
- `Record`/`RecordType`/`Capability` stay; registration becomes explicit at `install()` (no import side effect). `record_types.Ref` merges into `records`.
- `Entity`/`Audited`/`Versioned`/`Deactivatable`/`PartOf`/`RootVersions`/`load_for_command` stay.
- `SoftDeletable` stays as is; `restore()` / hard-delete policy only when the first user of it exists.
- `SqlAlchemyUnitOfWork`: features attach themselves as session hooks registered in a list; uow.py stops importing 7 features.
- `AuditTrail` → `data/history.py` (entity change history), apart from `auditing/` (request logs).
- `events/`: DomainEvent, EventBuffer, HandlerRegistry, RecordEvents; document handler order and failure semantics.
- `access/`: DataFilterSession, Specification, ScopePolicy, integrity (`Filter` → `ScopeFilter`); RecordAccess with `may_write` wired into CRUD update and actions, with no 403 change. A real scope policy is phase D.
- `SeedContributor` stays; add an idempotent apply for test/dev databases.
- `StateMachine` stays (workflow/); transition history and approval step in phase D.
- Trees stay; Sales comments removed from the base.

---
# DOMAIN-FREE CORE (supersedes the Sales-derived Groups 1–2 above where they differ)
Design: /srv/uniops/backups-amir/CORE_DESIGN_v3_20261204.md (v1 → v2 L0–L2 review → v3 L3 review). Rule: the core is designed for any application; existing systems are mapped onto it later, as a separate step.

## L0–L3 approved by the user (2026-12-04)
- L0 Kernel: ExecutionContext (Actor USER/SERVICE/SYSTEM, Clock, Locale, correlation, Origin); error family + RFC 9457; Severity/Finding (BLOCK, REASON, CONFIRM, WARN); Money/Quantity/Currency (HALF_UP at declared points, no cross-currency/unit arithmetic, UnitConverter supplied by modules); Registry; PlatformConfig (secrets masked); spawn(coro, ctx) in a fresh contextvars.Context.
- Time model: INSTANT (timestamptz UTC, shown via IANA zone rules of that instant's date), DATE (never zone-converted), TIME (+zone), LOCAL_DATETIME (local + IANA zone, for future wall-clock events); business_zone required; today() in business zone; zone-correct date filters; to_instant with explicit gap/fold policy; naive timestamp columns refused at install.
- L1 Metadata: Module manifest + install() → Catalog (no globals); RecordType with 7 kinds (MASTER, CONFIG, DOCUMENT, ENTRY, LOG, PART, READ_MODEL) as install-time rule sets; FieldDef (one definition, never generates writable DTOs); RecordRef; Criteria + PlaceholderDef; protocols for upward needs (SessionHook, RouteSpec, CatalogView, ActorResolver, RetentionTarget, AuditEntry, JobRequest).
- L2 Data: key-agnostic Entity + IntKey/UuidKey/natural key; Audited, Versioned (P0, explicit client-version compare), Deactivatable, SoftDeletable (dormant), PartOf, AppendOnly, Sourced, Owned/Hierarchical/Classified/Scoped (P1); UnitOfWork with ranked hooks, written commit algorithm, poisoned after flush error, owner-only commit, savepoint truncation of item lists; Check → Finding; ConstraintCodes; SQL is the single criteria evaluator.
- L3 Runtime: ranks 3.1 i18n/settings/events/observability · 3.2 auditing/history · 3.3 outbox/inbox/jobs · 3.4 retention; AuditSink out of band; outbox topics, statuses, leases, permissioned replay; inbox accept in own transaction; jobs with ScheduleState, single-flight index, queues; purge trigger + monthly partitions; settings version row per UoW, audited changes.
- Owner decisions: (a) security/failure records on a separate connection from the first version — yes; (b) at-least-once delivery + consumer dedupe — yes; (c) personal-data erasure via an audited anonymize path — yes; (d) separate job queues with per-queue concurrency — yes. Other §8 rows follow the documented recommendations unless revisited.

## L4 Access approved by the user (2026-12-04)
Design: /srv/uniops/backups-amir/CORE_DESIGN_v4_20261204.md §4.4 (v4 = independent L4 review B1–B4, I1–I13, M1–M9 applied, plus V1 actor_kind).
- Identity: single user status machine (invited → active ↔ suspended → deactivated; `active` derived); (issuer, subject) mapping; `RolePermission`; `UserSession` (hashed id, idle/absolute expiry, rotated on login, deleted on status change) + CSRF on unsafe methods + logout; `ApiKey` (prefix lookup, hashed with pepper, constant-time compare, rotation overlap, expiry/revoke/last_used, scopes ⊆ allowlist); `PrincipalRef(kind, id)`; `actor_kind` stored beside every `actor_id`.
- Permissions: deny by default; grantor must hold every key granted, editing a role you hold = self-grant, privileged keys need `access.grant_privileged`; last-admin guard on all four paths; bootstrap CLI `create-admin --issuer --subject`; login success/failure/logout and account/API-key events.
- Data scope: formula S = (⋁ roles (G_r ∧ K_r) ∨ G_all ∨ assignee ∨ record grants) ∧ K_glob; every action implies read; 14-row truth table + property test; three-valued NULL (never matches); post-image write check (`scope.write_out_of_scope`); `uow.integrity()` for uniqueness/tree/last-admin/sequence reads (counts only, never rows); scope enforced for exports, reports, jobs and notification recipients; SoD moved to workflow (L5); `StatementFilter` and `OwnerUnitResolver` as L1 protocols.
- Owner decisions (§8 rows 24–32), all as recommended:
  24 restrictions local to their role + global (`everyone`) restrictions on every path;
  25 store unit id, resolve the tree in SQL (no copied paths);
  26 resolve permissions per request; delete sessions on status change; cache only if measured slow;
  27 invite/admin approval; JIT off by default, creates `invited` with no roles;
  28 system admin role: explicit grants via sync, no wildcard, undeletable, edits audited, last-admin guard;
  29 delegation = delegated keys ∩ delegator's current rights, under delegator's scope; void when delegator not active;
  30 readable but not writable → 403; missing and concealed → byte-identical 404;
  31 PERSONAL fields masked unless reveal; no search/filter/sort on masked fields; mask tokens refused on write; reveal audited and rate-limited; — refined by row 60 (L9): masked for everyone; reveal-permission holders use Reveal; may_query = holds reveal, result stays masked.
  32 MVP L4 = RolePermission, UserSession+CSRF+logout, single status, last-admin + escalation guard, bootstrap CLI, login events, concealed-404 contract test; session list page (IAM-12) in build step B15; org rules, scope rules, delegation, grants, explain, service identities in later build steps.
- Contact stays Scoped (user did not ask to change it), so `OrgUnit` + `Hierarchical` columns are in the MVP.

## L5 Behaviour approved by the user (2026-12-04)
Design: /srv/uniops/backups-amir/CORE_DESIGN_v5_20261204.md §4.5 (v5 = independent L5 review B1–B3, I1–I9, M1–M8 applied, plus V2).
- Ranks: 5.1 workflow · 5.2 numbering, work · 5.3 documents, approval; workflow declares `TransitionHook`/`EdgePolicy`/`EdgeAuthority`; WorkItemOpened/Closed events.
- Edges: permission required (explicit `UseWrite.WRITE` fallback listed at install); transition takes `expected_version` + `idempotency_key`, row lock first; TransitionLog with record_version, ack digests and a create row; status never writable by PATCH/create; audited import path for historical status.
- Approval: `ApprovalGate` names approve/reject/return/recall edges; direct transition refused with `approval.pending`; only `Approvals.decide` fires them (with the version the approver saw); pending state locks the record and its PARTs; unlock cancels approval; `round` + partial unique index; holders resolved at step activation, re-checked at decide, re-resolved on `AccessChanged`; empty holder set → `approval.no_approver` admin item, never auto-pass; skip never satisfies `not_initiator`; SoD uses the latest occurrence in the round; Money thresholds with currency, missing currency condition → approval required.
- Work items: closed structurally on transition/delete in the same UoW; exactly-one-assignee CHECK; claim by conditional UPDATE; queue joined to `visible_ids`.
- Numbering: counter key (series, period, partition) by upsert; NO_REUSE in its own short transaction; GAPLESS under FOR UPDATE at post; install refuses period reset without the period token.
- Documents: `Totals` derived in before_flush rank 25, never client-writable; flow open amounts under `uow.integrity()`.
- Rule 7 exceptions named: AuditSink and NO_REUSE counters use their own short transaction.
- IdempotencyRecord moved forward to build step B6.
- Owner decisions (§8 rows 33–36), all as recommended:
  33 AssigneeGrant = read + the item's action on that one record, inside K_glob, function key still required;
  34 after return: restart at step 1 if the record changed, else resume; per-definition `resume_on_return` opt-in;
  35 number period from `Clock.today()` by default, optional `date_field` per series;
  36 P1 approval = sequential steps, any/all, reject/return/recall, delegation, SoD, no-approver item; parallel, n-of-m, reminders/escalation and the override settings UI deferred (approver/threshold values in code until then — supersedes the UI part of §8 row 9 for P1).

## L6 Application approved by the user (2026-12-04)
Design: /srv/uniops/backups-amir/CORE_DESIGN_v6_20261204.md §4.6 (v6 = independent L6 review B1–B3, I1–I11, M1–M6 applied, plus V3).
- Ranks: 6.1 query · 6.2 services (incl. idempotency) · 6.3 actions; L8 assembles /meta actions (QueryService.meta + ActionCatalog.meta).
- Queryable fields: filter/sort/group/total only when ListUse allows AND may_query → else 422 `query.field_not_queryable` (one code for masked and non-listable); `q` silently skips masked fields; install refuses PERSONAL+ default_sort/presets; cursor holds only queryable sort values.
- Write DTOs: `extra="forbid"`, apply `model_fields_set` only, explicit null clears, version required for Versioned types (422), system-owned fields refused at install.
- Paging: key_field tie-breaker, NULLS LAST, page/after exclusive, spec hash in cursor, offset depth cap 10 000 (MVP offset only; keyset in B11).
- Filters = L1 Condition via compile_criteria with per-kind op allowlist; `q` escaped and capped; filter/in/sort caps; per-list statement_timeout; limits are ListQuery/Action class settings.
- Command flow: 11-step contract (authorize → require → field policy → fields set → checks → flush → post-image → audit); `warnings[]` in responses.
- Acks bound via `bind_digest(finding, target)` to record@version or request hash; per record in bulk.
- Idempotency: create and custom actions use IdempotencyRecord (no response body stored; replay re-checks access and returns a fresh read; in-progress → 409); edges use TransitionLog, decide uses ApprovalDecision.
- Actions: version on actions/deactivate/delete; `applies` as Criteria; typed run; `target` (record|bulk|list); `confirm_code` as a CONFIRM finding; long_running → job.
- Loading: declared `loads`, batched REF labels via visible_ids, install refuses inner join to a Scoped table; export uses `page(action="export")`; importer writes through CommandService.
- Contact MVP gets `reactivate`; history paged; error-code table in §4.6.
- Owner decisions (§8 rows 37–41), all as recommended:
  37 exact count under the data filter, capped at 10 000 ("10 000+"); keyset pages total=None;
  38 INSTANT date filters in the business zone, UI states the zone;
  39 bulk per_record by default, inline ≤ 500 rows, above → job; atomic only when declared;
  40 "select all matching" re-evaluated as the actor at execution;
  41 IdempotencyRecord kept 24 h, success only.

## L7 Platform services approved by the user (2026-12-04)
Design: /srv/uniops/backups-amir/CORE_DESIGN_v7_20261204.md §4.7 (v7 = independent L7 review B1–B3, I1–I15, M1–M6 applied, plus V4).
- Ranks: 7.1 templates, files, search · 7.2 integration · 7.3 notify · 7.4 exchange, reports · 7.5 collaboration; Connection/SecretRef/OutboundGate/OutboundHttp built in B13.
- Output rule: output for X is rendered as X. Notification params = refs + NORMAL primitives only; data re-loaded and masked per recipient; recipients via `Recipients.permitted` (ACTIVE ∧ feature ∧ read key ∧ may(read)); pinned prints re-served only to the same reader/version/revision.
- Templates: ImmutableSandboxedEnvironment, registered-only loader, no |safe, render caps, DTO-only data, PDF url_fetcher allowlist (data: + registered assets), header CR/LF stripped, href http(s)/mailto; Renderer format_instant/date/money, refuses naive datetimes and floats.
- Files: attachment by default (inline allowlist raster/PDF), nosniff, CSP sandbox, RFC 6266 filename, sniffed type; `owner_ref` for parentless files; refcounted bytes deleted only by the retention job; `Scanner` required in prod.
- Email: real sends only when environment=prod; dev/test redirect or domain allowlist. Per-recipient outbox rows; Delivery unique (notification_id, recipient_kind, recipient_id, channel, kind); digest job; max_recipients; `work` channel dropped.
- Search: PERSONAL+ never Searchable, no snippets on masked fields, per-type step 2 + feature; tsvector on own table.
- Exchange: export audited + size cap; formula-injection prefix; import caps, defusedxml/read-only, error file, owner-only preview, single-flight commit.
- Integration: https, resolved-IP check + pinning, no redirects, response cap; private targets only via audited `allow_private`; HMAC signing with key rotation; delivery log; auto-disable; signature-authenticated inbound route class (CSRF-exempt) processed as the connection's ServiceIdentity.
- Reports/metrics under DataFilter as viewer (global metrics need scope="global" + permission); PrintFormat needs read + export scope.
- Owner decisions (§8 rows 42–48), all as recommended:
  42 P1 templates code-defined only; DB-editable with preview in P2;
  43 files streamed through the app; presigned URLs only for large files;
  44 external recipients only via `external=True` types with a fixed DTO, rendered as initiator, audited;
  45 scheduled reports: initiator authorizes, each copy rendered as its recipient;
  46 small-cell suppression off by default, opt-in per ReportDef;
  47 outbound webhooks carry thin events; consumer fetches with its own API key;
  48 INT-07 stays P2 (deliberate PRD deviation).

## L8 HTTP and bootstrap approved by the user (2026-12-04)
Design: /srv/uniops/backups-amir/CORE_DESIGN_v8_20261204.md §4.8 (v8 = independent L8 review B1–B3, I1–I13, M1–M6 applied, plus V5).
- Wire format: `_acks`, `_reason`, `version` taken out before the DTO parse; DTO fields starting with `_` refused; `Idempotency-Key` header; raw bytes read once, duplicate JSON keys refused, canonical body hashed.
- Install: `Definition.validate(catalog)` at L1; step 3 runs every capability and definition validator; ~60 refusal codes in one table, each with a failing-fixture test; transport step (cookies `__Host-`, Secure, HttpOnly, SameSite=Lax; no CORS; `Cache-Control: no-store` on /api; CSP, frame-ancestors none, HSTS); prod hardening refusals; `environment` required.
- Routes: typed path converters; collection routes under `/-/`; one route per Action; duplicate method+path refused; operation id `<module>__<name>__<verb>`.
- Pipeline: correlation → route class auth → CSRF → feature (404, before body read) → limits → parse → service (L6 order) → response built → shielded COMMIT → send; commit failure never returns 2xx.
- Errors: full handler table, `urn:problem-type:<code>`; `field.ref_invalid` identical for missing and hidden REF ids.
- ANONYMOUS actor for public routes; login start with `return_to` validation; logout POST under CSRF; `/metrics` on an internal listener; `trusted_proxies` for client address.
- Schema: CI autogenerate-vs-MetaData diff must be empty; readiness requires DB at head + triggers + partitions; `migrate --check`.
- /meta and /app-config: `private, no-cache`, ETag over catalog/settings/permission-set/locale/features.
- Owner decisions (§8 rows 49–53), all as recommended:
  49 `/api/v1` prefix from day one; deprecation headers later;
  50 delete = `POST /{id}/delete` with `{version, _reason}`;
  51 security rate limits counted in PostgreSQL over existing evidence rows; generic limits at the reverse proxy;
  52 separate web / worker / scheduler processes; embedded only as dev opt-in, refused in prod;
  53 prod API docs: admin-only `/openapi.json`, no Swagger UI.

## L9 UI approved by the user (2026-12-07)
Design: /srv/uniops/backups-amir/CORE_DESIGN_v9_20261204.md §4.9 (v9 = independent L9 review B1–B3, I1–I14, M1–M7 applied, plus V6). §4.9 now has subsections 4.9.1–4.9.15.
- Write rules: dirty fields only, explicit null clears (empty → null only when nullable), mask tokens never sent, version always sent, 409 `record.stale` keeps the user's edits, FindingsDialog resends with `_acks`/`_reason` only on user action, BLOCK never acknowledgeable, `warnings[]` after success, submit gated on isPending; Vitest per rule.
- Transport: one transport (fetch/axios banned elsewhere by lint); CSRF header from `__Host-csrf`; dispatch on ProblemDetails.code only; never retry 4xx; retry only 503/`request.retry` with the same Idempotency-Key; 401 → clear cache, one redirect with loop guard, dirty form → "session expired" dialog; correlation id shown.
- Actor safety: `/app-config` ETag includes actor kind/id + preferences version (L8 touch), fetched no-store at start and on actor change; BroadcastChannel login/logout + actor check on focus → hard reload; actor-rooted query keys; nothing sensitive in storage.
- `recordClient(rt)` over generated component types; FieldMeta generated from the OpenAPI `/meta` model (queryable flags, ops, currency/unit/precision, required/nullable, masked/revealable).
- Reveal: `POST /{rt}/{id}/reveal` (L8 touch), Reveal control, revealed value never auto-refetched, 429 handled.
- Lists, time and money per L6/L1 rules; `/app-config` ships business_zone + currency registry; no valueAsDate/valueAsNumber.
- CSP-compatible primitives verified under the production CSP in e2e; XSS rules (scheme allowlist, sanitized markdown only, noopener, inline allowlist); 404/403 by code; WCAG 2.2 AA with jsx-a11y + axe; `tsc -b` with a canary negative control and SDK drift check; 9.2a api / 9.2b session, i18n; client contracts for bulk, approval decide and work-queue claim.
- Owner decisions (§8 rows 54–60), all as recommended:
  54 one server MessageCatalog exported per locale (`export-messages`), ICU on the client;
  55 logical CSS properties + `dir` from locale now; RTL testing later (LOC-09);
  56 zone abbreviation shown whenever display zone ≠ business zone;
  57 `recordClient(rt)` generic client, per-type SDK in module code;
  58 strict `style-src 'self'`, style hashes as fallback, never 'unsafe-inline';
  59 visual regression P2; axe + keyboard checks in P0 Playwright;
  60 reveal: PERSONAL+ masked for everyone; reveal-permission holders press Reveal (rate-limited, one AuditLog row each) — refines §8 row 31.

## Final whole-document review + MVP decisions approved by the user (2026-12-07)
Design: CORE_DESIGN_v10_20261207.md (copied here as docs/platform/CORE_DESIGN.md). v10 = consistency review C1–C26 + buildability review P1–P16, S1–S9 applied. New §7.3 Build plan (milestones M0–M4, week-1 spikes, size, environment).
- Owner decisions (§8 rows 61–67), all as recommended:
  61 Reveal (FieldPolicy.reveal, POST …/reveal, Reveal control) is in the MVP; a masked value is `null` on the wire plus a per-record `_masked: [field…]` list; a write body carrying `_masked` → 422 `field.mask_token`;
  62 invite = one-time single-use expiring link that binds (issuer, subject) at the OIDC callback, audited;
  63 dev/test IdP = containerised mock OIDC server with fixed subjects + pytest fake-IdP fixture; real IdP in UAT;
  64 minimal config-driven FeatureDef + Features in the MVP (pipeline step 5 404 is real); admin UI in build step B17;
  65 MVP Contact without Sourced/Attachable (Attachable in B12, Sourced in B14);
  66 MVP `q` on name only, with a trigram GIN index (pg_trgm required); email not searchable;
  67 UniqueEmail CONFIRM disclosure accepted: code only, no record id/title, documented.
- Design phase complete. Next: M0 (kernel, data, UoW, migrations) + week-1 spikes, coded in this worktree only with the user's OK.

## Direction change by the user (2026-12-07): base-class library, not an installable framework
- User: "I don't want to install anything; I want to use these base classes and concepts in programming to make it organized and easier to handle and support."
- Chosen: **base-class library** (developers inherit Entity/Audited/Versioned/UnitOfWork/Service/ListQuery/StateMachine…; explicit routers; no module registry, no generated routes, only a small startup check) living in **one shared package `platform_core` in the repo** that Sales, EPMS and other services import.
- The concepts and rules of CORE_DESIGN v10 (time model, UoW, scope/404 contract, findings, masking, write rules, etc.) stay; the framework machinery (install()/Catalog/Module manifest, ~60 install refusal codes, generated CRUD routes, /meta-driven generic pages) is to be re-scoped before M1. M0 (9a158d9c) is library-style and is kept.

## Frontend designed like the backend (user, 2026-12-07)
- The frontend gets its own full, domain-free core design, same process as the backend (layers → independent review per layer → owner decisions). Current Sales `platform-ui` is used for ideas only — not copied, not a constraint.
- Goal stated by the user: define once (resources, fields, lists, forms, records) and reuse with configuration; the frontend knows the backend/API through definitions.

## v11 review round + ABP alignment (user, 2026-12-07)
- v11 (`backups-amir/CORE_DESIGN_v11_20261207.md`) re-scoped v10 to the library: manifest/Catalog/install()/generated routes removed, every guarantee re-homed (63-row table), gaps G1–G51 in one series from the frontend design and its three independent reviews (F0–F2, F3–F5, F6–F8, each 1 blocker). v11 open rows 68–81 are superseded by v12 where listed below; the rest stay pending.
- User principle: **the library offers choices through inheritance; it does not impose them.** Security and data-integrity rules are guaranteed by the base classes; everything else is a default the developer changes by inheritance or an option.
  - Row 68 revised: no forced string ids. Key type is the developer's choice via `Entity[TKey]` (int → JSON number, UUID/str → string, composite → object); `RecordRef.id` stays text because it spans types.
  - Rows 71/76/77 revised: `tel:` links, ordering ops on TEXT/BOOL, `''`→NULL become per-field options with safe defaults. Row 79 (gated edges never in bulk) stays fixed (security).
- User: **follow ABP Framework's model.** Approved:
  - `Entity` (composite keys via `get_keys()`) and `Entity[TKey]`, plus `CreationAuditedEntity/AuditedEntity/FullAuditedEntity[TKey]`, `AggregateRoot[TKey]`, `EntityDto[TKey]` and ABP-style paged DTOs (spike: works on SQLAlchemy 2);
  - (a) generic `Repository[TEntity, TKey]` comes back (reverses v11 §1 rule 10 / DAT-15), with the data filters and scope enforced inside it;
  - (b) `CrudAppService[...]` is the main service base, with CommandService/ListQuery underneath;
  - (c) a `new-entity` command that writes explicit, editable files (P1);
  - (d) frontend v2 follows ABP's extensible-UI pattern (entity props, entity actions, toolbar actions, form props).
  - Also to add: method decorators (authorize, unit of work, disable auditing), domain service (Manager) and value-object guidance, object extensions, distributed lock, entity cache, generated client proxy (row 75).
  - Deliberately not taken from ABP: AbpModule/DependsOn (= install), Auto API Controllers (routes stay explicit, one-line helper instead), multi-tenancy (single organization), DI container.
- Next: backend v12 (v11 + ABP alignment + the revised rows) and frontend v2 (three reviews' findings + ABP extensible UI), then an independent cross-document review.

## Cross-review v12 ↔ frontend v2 decisions (user, 2026-12-07)
- Cross-review (`backups-amir/CROSS_REVIEW_v12_v2_20261207.md`): 2 blockers, 18 major, 16 minor; architecture agrees, wire contract does not. Approved:
  1. JSON members are **camelCase on the wire** (ABP style); Python stays snake_case via a Pydantic alias generator; the frontend writes no wire DTO by hand, everything is generated from OpenAPI (row 82, FD-16).
  2. **One `generate-proxy`**, on the frontend side, reading OpenAPI only; the backend only produces OpenAPI with complete `x-platform-*` metadata (fixes X-2, X-4).
  3. `X-Actor` = actor kind + id only, no session id; a same-user re-sign-in reloads nothing (X-9).
  4. Bearer strategy uses `credentials: "omit"`; the backend refuses a request carrying both a session cookie and a Bearer token (X-12, FD-21).
  5. Lint: only security/data-integrity rules are mandatory; the rest are defaults an area can switch off (X-20, the choices principle).
  6. Soft delete (row 90): filter and guard in the MVP; no delete action in the MVP Contact routes until restore has a UI.
  7. Version skew (row 97): a compatibility epoch that changes only on breaking releases, compared with the epoch baked into each generated client; no hash-per-deploy reload notice.
- All other rows 82–97 and FD-16..22: the documents' recommendations as amended by the cross-review.
- Next: one author revises both documents together around a single shared "API contract" section (backend v13, frontend v3), then a short contract-only review.

## Data-layer stability + existing systems set aside (user, 2026-12-07)
- User: "after we start the project, changing design and developing should not affect the data layer … version by version add more features." Adopted as: **after M1, design changes and new features never break, rewrite or move existing data; schema changes are additive only.** Rules to be designed in a data-stability contract before M1: core data shapes frozen at v1 (keys, audit/version/soft-delete columns, time/money/decimal storage, naming, platform tables); expand/contract in two releases for any drop/rename/type change; a CI migration check refusing destructive operations without an explicit second-phase marker; statuses and kinds stored as text, not PG enums; ExtraProperties (JSONB) for late fields; evidence (audit/history/logs) append-only and readable across versions.
- User: **ignore existing systems for now; design the best system.** Adoption/legacy-table mapping is out of scope; existing systems move toward this design later. Completeness decision "A" (legacy tables) is dropped.
- Design files moved to `/srv/uniops/backups-amir/platform-design/` (README there; superseded versions in `history/`, reviews in `reviews/`). Older paths cited above now resolve inside those folders.
- Next (proposed): data-layer design + independent review (field kinds and storage, platform tables and where they live, additive-only rules and migration check, "five future versions" test) → M1 build spec + the 24 readiness contradictions → final readiness check.

## Data-stability contract v1 review decisions (user, 2026-12-07)
- Contract v1 (`platform-design/DATA_STABILITY_CONTRACT_v1_20261207.md`) and adversarial review (`platform-design/reviews/DATA_CONTRACT_REVIEW_v1_20261207.md`: 3 blockers, 21 major, 14 minor; 21 future-feature scenarios). Approved:
  1. **Topology B2b for v1:** one database; shared `platform` schema (identity, org, roles, permissions, shared reference data) with real FKs; one schema per application; runtime tables (audit, history, outbox/inbox, jobs, idempotency, numbering, work items, files, settings) per application schema or platform as the contract specifies. The `platform` schema shape is identical to the B3 shape, so moving an application to its own server later (B3 via PostgreSQL logical replication) is operational, not a data-shape change. The per-row outbox/inbox replica design of v1 §3.6 is dropped.
  2. **PERSONAL values in history/evidence:** default = never stored in clear; history records "changed" + a keyed hash. Crypto-shredding (per-subject keys) may be added later as an opt-in for new fields.
  3. **Field encryption:** no application-level encryption in v1 (database/disk encryption only). A field that needs application-level encryption must be declared so when it is created; this rule is frozen. Encrypting an existing field later is a documented non-additive limit.
- Next: contract v2 fixing all 38 findings and the non-additive scenarios (fix or state as a known limit), closing every linter bypass.

## Data-stability contract v2 open questions (user, 2026-12-08)
- Q1 (evidence names): evidence stores actor ids; **users are soft-deleted, never hard-deleted**, so the name is resolved from the (possibly soft-deleted) user row at read time. A later erasure duty anonymises the personal fields of the user row (a platform row, not evidence); evidence is never rewritten.
- Q2 (IP in security_event): "do not be strict, but keep it safe" → the clear IP/user agent is kept for a limited, configurable retention in a restricted table (read needs a dedicated permission, every read audited), then replaced by the keyed hash; the hash is kept long term. Default retention short (e.g. 90 days), configurable.
- Q3–Q12: approved as recommended (runtime tables per application schema; minimal-scale decimals; open sets on the client for kinds/states/codes; physical drop only with owner approval and at least two releases after retirement; rich text as Markdown with one shared sanitiser; retired members stay on the wire until the next compatibility epoch; grants/memberships revoked not deleted; production rewrite/drop guard; ICU locale for new databases; separate `*_by_kind` columns and plain numeric with CHECKs).

## Scope split after data-contract v2 review (user, 2026-12-08)
- User: we are designing the base engine. Agreed split: **now (frozen in M1)** = table/column shapes of the base classes, field kinds and storage, the additive-only rule and the migration check (an engine tool), the `platform` schema tables. **Later, an "Operations stage"** = concurrent deploys of several applications, backup/restore runbooks, exact database role grants, the production guard. Operations items are listed, not lost.
- Applied as recommended defaults, pending the owner's explicit confirmation: (1) a recorded "definition sync" path may update labels of seeded definitions but never change or delete a key (DV-10); (2) separate HMAC keys per purpose, IPv4/phone enumerability stated as a known limit (DV-11); (3) no table stores actor names, except an explicit "name at the time" PERSONAL field on documents that must be reproduced or are sent outside, erased with the person (DV-8).
- Keyed hashes (user, 2026-12-08): keep for API-key secrets and for security_event IP/user agent (attack correlation); **remove from history of PERSONAL fields**: history records only "field changed" (who, when), no value and no hash. DV-10 definition sync and per-purpose keys confirmed.

## Delivery approach and stage-1 decisions (owner, 2026-12-08)

Design files: `/srv/uniops/backups-amir/platform-design/DELIVERY_PLAN_v1_20261208.md` (the plan, replaces the M1 build spec as a plan) and `CLASS_STRUCTURE_v1_20261208.md` (class map, to be approved in stage 0).

1. **Delivery in small runnable stages.** The architecture is fixed from the start; every stage proves one capability from data and service to UI. Stage 1 = module `catalog` end to end with real identity.
2. **Start of the data-stability commitment:** the first deployment that holds real data to be kept, even a trial one. Stages 1–3 use synthetic, rebuildable data and follow the frozen type, naming and CHECK rules from day 1; golden samples for keys and formats come with the first implementation; the full migration linter, expand/contract and the upgrade test are ready in stage 4, before real data.
3. **Identity is real in stage 1:** users, roles, permission definitions, user→role and role→permission assignments, real sessions (secure cookie, expiry, logout, CSRF on unsafe methods); first users and roles from the seed path. Stage 3 tests a permission revoked during an open session.
4. **References to partitioned (ENTRY/LOG) rows carry `(id, created_at)`** in API, events and storage; reads use the pair (option A).
5. **Event consumers (A-2):** the consumer writes its changes and `processed_message(consumer, message_id)` in one transaction; the sender records the outcome separately; an external effect declares an idempotency key or a reconciliation read per target.
6. **Administrator-maintained lists** (the stage-1 flat list): `Entity[UUID]` + unique editable `code` + deactivation; `Entity[str]` only for developer-owned code lists.
7. Direction: ABP for module and service boundaries, shadcn/ui for composing and distributing UI components (one shared package owns the component source).

Stage-0 decisions (owner, 2026-12-08, later the same day):
- **D0-1 approved.** A business module = its own schema + one write path; other modules use only its public contract (`contracts`, events, `rv_*` views). A separate database role per module is the default, not a requirement (a deployment may relax it with a reason). Platform modules share schema `platform` with explicit **per-table ownership**.
- **D0-3 approved** for resources that explicitly declare global access: `AllScope` is a per-resource choice, never a fallback; a `Scoped` type without a valid scope policy is refused by `check_app`.
- **D0-4 approved.** One outer unit of work per application operation in the owning module; inner calls of the same module join it; a call into another module runs in that module's own unit of work; "only after the first commits" = an event under A-2.
- **D0-8 approved** for the disposable stack: Dex with static test users; seeded users bound to roles by `(issuer, subject)`; PR 1 checks the same issuer is reachable from the browser and the API container. Idle 30 min / absolute 12 h are configurable trial values; production values are set before the first real deployment.
- **D0-7**: the three-way UI-base spike runs beside PR 1 and 2.
- **D0-9**: class map accepted for further design. Final OK for implementation depends on three corrections, applied in the design files the same day: (1) every `IntegrationService` method declares `@authorize` or `@internal_only(callers=…)`; a use-case permission in one module never implies a read in another; (2) flow 1 uses the contract path `/api/v1/catalog.category/{id}`; flow 2 checks the category in `RequestAppService`, with check-time meaning (no cross-module lock); (3) list transient state keyed by instance id, saved layout per placement (A-7 corrected).
- **PR 1 may start**: disposable stack, `/health`, Dex reachability, teardown. Full sign-in, cookie and session tests belong to PR 3a. Each correction is closed before the part that uses it is built.

## Earlier M1 questions and PR 2 additions (owner, 2026-12-08)
- Approved: `get_keys()` is final and `Repository.delete` takes no reason (two ABP deviations); the small defaults (LONGTEXT 100,000, CODE pattern `^[A-Za-z0-9_.:-]+$`, …); severity spelled `reason_required`.
- PR 2 tests added at the owner's request: reactivation after the code was reused is refused and the row stays inactive; every Category test runs on a database built from empty by the real migration chains, and `migrate --check` proves no difference between models and migrations.
- D0-7 spike criterion extended: among the candidates that pass accessibility and CSP, prefer the one whose second use of a form (page → dialog) changes only placement settings, not focus, error or submit logic.

## Stage 1 build decisions (owner, 2026-12-08, evening)
- **D0-9 approved for implementation** with tests added: the `IntegrationService` caller list and no route for `@internal_only` (stage 3); two identical list instances keep independent state (stage 2).
- **PR 3a** (accepted at `dabd4d5e`): real browser HTTPS sign-in through Dex; the Secure cookie, CSRF refusal, expiry and logout checked on the browser path; evidence schema before its tables, checked on an empty database; a refused write leaves no row and exactly one `denied` row.
- **PR 3b** (accepted at `8b03ce21`): CSRF per contract §8.3 (read the session without extending it; cookie = header = session hash; then extend); the real Category API authorizes before writing and its success audit row shares the write's transaction; one Problem Details shape for every route, `correlationId` = `X-Correlation-ID`.
- **Security limits (contract §8 row 51): option (a).** PostgreSQL counters for security events; generic rate limits at the reverse proxy; the identity provider sets its own password-attempt limit.
- **`security_event` stays as it is in the trial stack**; the split (hash in the event, raw value in a restricted table, DSC §1.19) is done before stage 4.
- **Review of `8b03ce21` before PR 4** (owner): the UI-base spike may start; before the Category form and list connect to the API, the client-facing contract is fixed: field kinds from the backend's own field definitions (one vocabulary, the contract §13 enums published), the write body schema carries `version` and the other reserved members, `X-Actor` and `X-Api-Compat` on responses, a minimal `/app-config`; a browser test proves the cache is separated per account (account switch with a late answer of the previous account). FD-7 has **three** candidates in every document; the winner's record states exactly which settings change when a form moves from a page into a dialog, and the same measure is kept for later components. Partitioned-record identity (`at`), `version` on recompute and two stage-4 tests are settled before the contracts that use them (status in DELIVERY_PLAN §8).

## FD-7 and PR 4 (owner, 2026-12-08, night)
- **FD-7: React Aria Components**; Base UI stays the second choice. Only the shared `ui` package imports it; page and dialog use the same `RecordForm`, differing only in placement settings (`onSaved`, `onCancel`, `autoFocus`).
- **iOS and the CSP (row 58 (a)):** strict `style-src 'self'` plus two SHA-256 hashes for React Aria's fixed style texts (`usePress`, `usePreventScroll`); no nonce, no copy of the package CSS, never `'unsafe-inline'`; `index.html` stays static. The hashes live in the shared SPA serving config (`platform-web/csp.json`); the CSP test runs on the final build with the deployment headers, so a React Aria change that alters either text fails it.
- **iOS support is claimed only after a real iPhone check:** background scroll lock, keyboard opening, picker, and focus return with VoiceOver.
- **Save after correcting the last field:** the shared field reserves its error space; in both placements the first click after the correction sends exactly one save request (tested).

## Reviews of d3c26121, 9bf719b9, f92591c4, aabc9f8a and a9d423b5 (2026-12-09; reviewer reviews, not owner decisions)
- **F-2 reopened and still open** until the owner closes it. Fixed in `9bf719b9` (only the latest bootstrap commits the actor tag and the session config, together), `f92591c4` (the fence epoch is noted when a request is sent and checked when the header arrives and after the body, for every authenticated answer, untagged errors included) and `50541d2d` (the generator recognises the bootstrap from `x-platform-op` and emits `defineBootstrap` at the backend's prefix; `send` has no option that reports or adopts a tag; `SessionStore` accepts only a `defineBootstrap` reader; the fence is not on the package entry) and `e42763cc` (a 304 without the tag is `client.actor_tag_missing`; the fence listener is attached by `PlatformProvider` and detached on cleanup). and `a1aefc36` (review of `a9d423b5`: a body that fails to read after a switch is `client.actor_changed`; a failed background revalidation keeps a ready session only when the failure is untagged or tagged with the same actor (`7cab2aa7`: a problem tagged with another actor, or a tagless 2xx, drops the cache, clears the fence and shows the error); `defineBootstrap` moved off the public entry to `@platform/web/generated` (the library checks a path ending in `/app-config`, the generator pins `<prefix>/app-config`); generator checks tightened). The reviewer's draft closing table is in DELIVERY_PLAN §8. Each fix's new tests fail on the code before it, with one exception: the store tests of `e42763cc` fail there only because `attach` did not exist yet.
- **What the bootstrap guarantee is:** an app cannot get a bootstrap reader by accident (it is not on `@platform/web`). A hand-written import of `@platform/web/generated` with a hand-written `…/app-config` operation remains possible in JavaScript; that is a deliberate act for code review, not something the library prevents.
- **Re-reviews of `a1aefc36` and `7cab2aa7`** (reviewer re-reviews, 2026-12-09): a background `/app-config` failure tagged with another actor was kept as ready (a regression of `a1aefc36`), fixed in `7cab2aa7` (`ApiProblem.actorTag`); a bootstrap 2xx tagged with another actor whose body cannot be read was also kept, fixed in `ff1b8b2a` (`ClientRefusal('client.body_unreadable', tag)`, bootstrap answers only). Rule now: a failed background revalidation keeps the session only when it carries no tag or the same actor's tag, and never for a 2xx without the tag.
- A `304` is not expected (`cache: 'no-store'`, no conditional headers): untagged it is `client.actor_tag_missing`, tagged it is the problem `http.304`; never data.
- `acceptance.sh` compares the backend's live OpenAPI export with the committed document before anything else.

**Reviewer's recommendations, awaiting the owner's approval (not decisions):**
- **Portal adoption test** (no longer proposed as stage 2's first task, see 2026-12-10 below): (Bearer token accepted by the platform backend, `credentials: "omit"`, keep-alive tab state, account switch clears only platform data in a shared `QueryClient`) in a Sales test environment that also serves as the second application.
- **Standalone `platform-web` package:** accept for stage 1. Before stage 2 is accepted, a second application consumes it through its public entry and exported types; it runs the custom-prefix bootstrap test and uses one list definition on a page and in a `RefPicker`.
- **Plain CSS:** accept; tokens and shared component styles stay in `ui`.
- **Zod:** defer for stage 1; the generated metadata is the source of the rules. If Zod is needed later, its schemas are generated from the same contract.
- **F-5:** limit `record_redirect` to mergeable root records; ENTRY and LOG rows are never a redirect's source or target. A reference to an ENTRY or LOG row carries `RecordRef.at`, the target row's `created_at`, which is part of that row's identity.
- **F-6:** on a versioned record, when a recompute really changes the stored derived value, bump `version` in the same transaction; a run that changes nothing keeps the version; keep the user's recorded local time and time zone.

## Stage 2, first step: one list, several places (2026-12-10)
- **Working order** (reviewer's recommendations passed on by the user; awaiting the owner): `ListPlacement` + `RefPicker` on the existing category list; then one typed extension from a second module; then module `requests`; then Sales as the first existing system moved onto the core, starting with the customer list and the customer picker of the order form. Portal and Sales adoption tests may run in parallel and do not set the core's order.
- **Success measure:** a developer builds the next module with less code, and a shared behaviour is changed in one place for every module that uses it.
- **Where a limit is fixed:** in the core when an independent second app would hit it too; otherwise in the part whose old assumption causes it (Portal, Sales, Shell, `identity-api`).
- **As built:** a list is defined once (`defineList`); a place is `definePlacement` (id, what a row does, a subset of the columns, page size, the shape of a fixed filter); the fixed values come from JSX, are required by the type and at run time, and are checked against the server's filterable fields. Search, sort and page belong to the mounted instance (A-7, owner 2026-12-08); other fixed values start a new instance, so no row of the previous parent is shown.
- **A-6 (pickers over a placement) is still a proposal for the owner.** Built as proposed, single selection only: choosing a row picks it and closes the dialog; arrows move without choosing.
- **Component gallery** (user, 2026-12-10): `platform-web/gallery/` shows every exported component in its states, so the look is seen and approved before `requests` and Sales use it. Seeing it found two defects, both fixed in `ListView`: a list that failed to load also said "No records", and the page buttons of two lists on one screen had the same accessible name.
- **Look, first round** (user, 2026-12-10): required mark; a clearly marked chosen row (tint, bold, side bar); number columns aligned at the end from the field's kind; 44 px targets for fingers; disabled `TextField` and `RefPicker`; a list in a narrow box draws each row as a card with every column named (FE §4.5 "Mobile cards", the simple form: the same table, styled; `cardCell`, badges and the sort menu are not built).

## Stage 2, second step: a second module adds to the category list (2026-12-10)
- **Module `notes`** (one note per category) adds a column and a row button to catalog's list. `catalog` has no line about it; `app/composition.ts` joins them (FD-20: explicit, nothing registers itself). Removing the module is removing its lines in `apps.py` and `composition.ts`.
- **As built:** `defineListExtension` + `extendPlacement` (add, addAfter, addBefore; additive only: an extension cannot remove or replace the list's own columns). Names are `<module>.<name>` (A-5, proposed). An unknown anchor puts the column last and is reported in `placement.problems`, which the app's test expects to be empty.
- **Data of an added column** comes through `defineRelation`: the related module's own list, filtered by `in`, 50 keys per request, after the list itself. If that module is down, its column says "Unavailable" and the list works. Two related records for one row are an error, not a silent first one. The column is never sortable.
- **Permissions:** without the extension's key there is no column, no button and no request; the server refuses in any case.
- **References between modules:** `external_ref_column(target, key_type)` stores the other module's key without an FK (D0-1); inside one module `ref_column` stays required. `notes` asks `CategoryLookup` whether the category exists (next section).
- **Boundary tests:** `tests/architecture/test_modules.py` (`MODULES`: only listed edges, only `contracts`, no cycle, no unused edge) and `platform-web/src/app-modules.test.ts`.
- **Size** (non-blank lines): backend module `catalog` 138, `notes` 117, migrations included; client `catalog.ts` 25, `notes.tsx` 27, `composition.ts` 8. The backend of a small module is still mostly fixed text, which is what `new-module` should write later.
- **Not built:** remove/move/replace of columns, computed columns without a relation, toolbar and form additions from another module, an actions menu ("More").

## Stage 3, first step: a module asks another module (2026-12-10)
- **As built:** `catalog.contracts.CategoryLookup` is a `Protocol`; `CategoryLookupService(IntegrationService)` implements it inside `catalog`. `ModuleDef.provides` and `ModuleDef.uses` are the wiring; a service calls `self.integration(CategoryLookup)`.
- **Who may call** is written by the owning module on every method (`@authorize(key)` or `@internal_only(callers=…, reason=…)`); a method without it refuses the class, an override must say it again. `uses` names the methods, so `notes` may read names and nothing more.
- **Owner's acceptance tests** (`tests/services/test_integration.py`): a module that is not a caller is refused at start (`integration.caller_not_allowed`) and on a direct call; no HTTP route serves an `IntegrationService`. **Not built:** `expose=True` and `service_route`, so today no route can exist at all; the test must be extended when they arrive.
- **Where it runs:** in a unit of work of the owning module, opened with the new `join="other_module"`; a plain nested call is still `uow.nested`, and one module never appears twice in a chain. The transaction is read only in PostgreSQL. A writing method is not supported yet.
- **Differences from CLASS_STRUCTURE §3:** `require_active` takes `field=`, the caller's field the error belongs to; `notes` is a caller of `get_many` besides `requests`. Calls are not counted in metrics (no metrics exist yet).

## Stage 3, module `requests`, first slice (2026-12-10)
- **What it is:** a request with a title, a category and details: draft → submitted → approved or rejected. Two people are needed. Reason to exist: a module with behaviour, to see which core pieces are really needed.
- **Rules in the root** (`modules/requests/domain/entities.py`): only the writer changes and submits a draft; only a submitted request is decided; the writer never decides. One method, `refusal(op, actor)`, answers the enforcement and `_allowed`/`_refusals`, so the buttons cannot differ from the server. A CHECK constraint holds the two-person rule too. *Chosen by the builder, for the owner to confirm:* a decision is final, there is no "withdraw" or "send back", and everyone with the read key sees every request.
- **Record actions:** `@record_action(id, permission=, reason=)` on a service method; the core authorizes, locks the row, compares the version, saves, audits and publishes `POST …/{id}/actions/{id}` (contract §7.4).
- **The category** is confirmed by `catalog` on create, change, submit and approve (true at that instant); rejecting stays possible when the category was closed meanwhile. A reader without catalog's read key still sees the category's name, because `catalog` allows the module to show it.
- **Client:** `RecordActions` (always asks first; sends the version that was on the screen; waits while the page has unsaved changes), `RecordDetails`, `ListPage`, `useRecord`, reference fields in `RecordForm` with a picker handed in by `composition.ts`.
- **What the module showed about the core:** (1) a record action needs no idempotency key to be safe: a repeat carries a version that is gone and gets 409; *creating* twice is still possible after a lost answer, so `IdempotencyRecord` is needed for create first. (2) Two actions and one state field did not need `Approval` + `Workflow` + `StateLock`; those wait for a second document or a multi-step approval. (3) `ChangeSet`/history is missed at once: the audit row says who did what, not which values changed.
- **Not built:** lines (`PartOf`, `LinesPatch`, `LinesEditor`), idempotency, history and its tab, bulk actions, action inputs, approval tasks or notices, data scope.
- **Size** (non-blank lines, migrations included): backend `catalog` 180 (with what it offers others), `notes` 124, `requests` 232; client `catalog.ts` 20, `requests.tsx` 11, `RequestPage.tsx` 30. The category list page lost its own file (`ListPage`).
- **Checked:** five rules broken one at a time in a copy (writer decides, anyone edits, category not asked on approve, caller list ignored at start, and on a direct call); each turned its own test red.
