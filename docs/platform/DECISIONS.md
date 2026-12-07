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
