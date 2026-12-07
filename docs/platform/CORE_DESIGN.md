# Enterprise Application Platform: Core Design (v10, 2026-12-07)

Design only; nothing is built, migrated or committed. **Scope:** a reusable Python/React platform for single-organization business applications; not SaaS, so no tenant column, tenant filter or edition (SAAS-01..10). Business modules are mapped onto this core in a separate step, so none is named here.

**Inputs.** PRD v2 (334 requirements, 27 domains; IDs such as `DAT-04` cite it). Generic findings from six reference platforms: **ABP**, **BPZ** (ASP.NET Boilerplate/Zero), **D365** (Dynamics 365), **SF** (Salesforce), **ODOO**, **FRAPPE**. Agreed generic decisions: key-agnostic base classes (key chosen per entity), RFC 9457 errors, `PlatformConfig` + `install()`, a unit of work with features attached as hooks, deny by default, append-only evidence.

**Conventions.** P0–P3 = PRD priority (a class serving several requirements takes the highest). *Module* = a business package built on the platform. *Record type* = an entity class the platform knows. Neutral examples only: `Contact` (master), `AssetType` (config table), `Request` + `RequestLine` (document with lines), `Category` (tree), `Setting`. v10 (C16): in section bodies, a `Bn` in a heading or comment names a review blocker of the version written beside it ("v6 B2"); a build step is always written "build step Bn" (§7.2), sub-steps "build step B5a".

## Changes in v10

v10 applies two final whole-document reviews of v9: a consistency review (C1–C26) and an MVP buildability review of §5–§7 (P1–P16 for its blockers and important items, S1–S9 for its §5 mismatches). The owner approved L0–L9 and decided §8 rows 1–60 as recommended; row 60 refines row 31: PERSONAL and higher are masked for everyone, and a holder of the reveal permission presses Reveal, which is rate-limited and writes one AuditLog row. No approved decision changes meaning. The buildability review's seven owner decisions are added to §8 as rows 61–67 and are **not decided**: the body follows the recommended option and labels each such place "pending owner decision §8 row N". Because row 61 (a) moves reveal into the MVP, the P marks the consistency review proposed ("P0 mask, P1 reveal (B5), P2 write") are written "P0 mask and reveal (pending §8 row 61), P2 write". New section: §7.3 *Build plan*.

| ID | Section | Change |
|---|---|---|
| C1 | §4.4 *Field policy*; §4.8 PATCH example; §8 row 31 | "Holders read plain" removed in all three places: PERSONAL and higher masked for every actor; a holder of the reveal permission uses Reveal; `reveal()` names 403 `field.reveal_denied`; row 31 marked "refined by row 60"; headings cite §8 rows 31, 60 |
| C2 | §4.4 `FieldPolicy`, *Field policy* | `may_query` = the actor holds the field's reveal permission; the field stays masked in the result |
| C3 | §5.1; §7.1 | MVP Contact drops `Sourced` and `Attachable`; they return in build steps B14 and B12 (with P1; pending §8 row 65) |
| C4 | §4.1 and §4.2 tables; §7.1 L1/L2 | `Condition`, `Criteria`, `compile_criteria`, `admits`: P0 (list filters), P1 (stored criteria) (with P2) |
| C5 | §7.2 B3, B15; §8 row 23 | Inbox admin page moved to build step B15; row 23 reads "inbox in build step B15" |
| C6 | §7.1 L8; §7.2 B2 | `/metrics` removed from the MVP; added once, in build step B2 |
| C7 | §4.8 *Schema and readiness*; §4.3 evidence rules | readiness checks the triggers on the evidence tables that exist (`ChangeSet` from build step B1) |
| C8 | §2.2, §2.5, §4.4 table, §4.9.15 | reveal P marks unified as "P0 mask and reveal, P2 write" (pending §8 row 61; the review's "P1 reveal (B5)" is overtaken by row 61 a) |
| C9 | §4.1 `Record`; §4.5 and §4.7 declarations; §5 | one `__init_subclass__` rule: platform records derive `record_type`/`label`, `read` always required (added to `TransitionLog`, `ApprovalDecision`, `Connection`, `NotificationRule`, `WebhookSubscription`); `at` dropped; one nested capability kwarg shape |
| C10 | §1 rule 7 | third own-transaction exception: `Inbox.accept` |
| C11 | §3; §4.0; §4.7; §6 | `SecretRef` declared in L0 (`kernel`); integration re-exports it |
| C12 | §4.3, §4.5, §4.7 | declared `RecipientResolver`, `NodeMoved`, `UserPreference`, `Assignee` |
| C13 | §4.1 `FieldDef`; §4.8 refusal table | `FieldDef.reveal: str | None` names the reveal permission (chosen over a naming convention) |
| C14 | §4.7 *Integration* | "(§4.8 step 6)" → "§4.8 *Route classes*, install step 6b" |
| C15 | §4.5 end | new L4/L5 error-code table with statuses |
| C16 | Conventions; body | bare `Bn` in the body: review items carry their version ("v6 B2"); build steps read "build step Bn" |
| C17 | §4.4 identity and access; §6 | last-admin guard leaves `User.set_status`; `UserStatusChange` (access) runs `GrantGuard.check_admin_kept`, then `set_status` |
| C18 | §4.3 events; §4.4 | `AccessChanged` declared in events (3.1) |
| C19 | §4.9 sketch, 4.9.2, 4.9.3, 4.9.15; §6 | `send` gets the actor and session-expired hooks injected by `session` (`registerSessionHooks`); query keys move to 9.2b |
| C20 | §4.7 integration | webhook auto-disable emits `WebhookSubscriptionDisabled`; notify subscribes |
| C21 | §4.0 | `UnitConverter.convert(context: tuple[str, str] | None)` |
| C22 | §4.1 | `NavItem.permission: str | None = None` (None = any signed-in actor) |
| C23 | §4.5 `transition`, *Concurrency and retries*, *Decide*; §7.2 B6a | an idempotent replay still runs `edge.permission` and `require(ref, read)` |
| C24 | §4.7 *Files* | an owned file requested by anyone else: 404 `record.not_found`, same bytes |
| C25 | Changes in v9 | "seven owner decisions, rows 54–60, decided 2026-12-07" |
| C26 | §8 rows 1–14; v3 block | headed "Decided: as recommended" |
| P1 | §7.1 *The MVP `crm` module*; §4.1 `Module.services`, `__fields__`; §4.4 `AccessField`; §5.1 | full MVP `crm` manifest: Contact (Record, Scoped, IntKey, Audited, Versioned, Deactivatable), `ContactType` CONFIG, DTOs, PermissionDefs with the reveal key, `UniqueEmail`, the name search index (row 66), the platform `unit` access field from org, `fields_of(Contact, …)` after mapping |
| P2 | §4.1, §4.2 tables; §7.1; §7.3 | criteria compiler P0 for list filters; Hypothesis property test in the MVP |
| P3 | §2.6; §4.3; §7.1 L3; §7.2 B17 | minimal config-driven `FeatureDef` + `Features` in the MVP (pending §8 row 64) |
| P4 | §4.2 `PartitionedKey`; §4.3 evidence rules; §4.8 readiness and CLI | primary key (id, created_at) on partitioned evidence tables; `migrate` creates N months ahead; readiness checks installed tables only |
| P5 | §4.4 `Provisioning`, `Invitation`, *Invitations*; §4.8 route classes, sign-in | one-time invite link binds (issuer, subject) at the callback (pending §8 row 62) |
| P6 | §4.0 | `SecretRef` in L0 (with C11) |
| P7 | §4.6 *Loading and joins*; §7.1 L6 | MVP `_allowed` = `authorize` ∧ trivial scope ∧ `active` flag; `/meta` actions empty |
| P8 | §4.6 *Idempotency*; §4.8 *Wire format*; §7.1 L6; §7.2 B6c | canonical body and `request_hash` in the MVP |
| P9 | §4.4 table; §7.1 L4 and Tests | post-image check in the MVP, tested under a test `ScopePolicy` |
| P10 | §4.4, §4.6, §4.8, §4.9.5, §4.9.6, §7.1 | reveal in the MVP; masked value `null` + `_masked` (pending §8 row 61) |
| P11 | §4.4 org; §7.1 L4 | `org.unit` read-only record type, `OrgRootSeed`, flat unit picker until build step B4 |
| P12 | §7.2 | step fixes: History keyset in B1; `AccessActorResolver` in B2; Inbox page in B15; DOCUMENT enabled in B7; `Sourced` in B14; `SoftDeletable` in B12; HSTS in B2; `/metrics` once |
| P13 | §7.2 | B5 split into B5a–B5c and B6 into B6a–B6c; a done column per step; example modules named |
| P14 | §4.8 *Install refusal codes*; §7.1 Tests | refusal fixture test scoped to the codes of installed packages |
| P15 | §7.1 Tests; §4.6 | the 12 missing MVP tests; 409 `record.not_active` for deactivating an inactive row |
| P16 | §6; §4.1 `Record` | `tests/install/`; Alembic `version_locations`; every RecordType kwarg on `__init_subclass__`; LOG records derive `record_type`/`label` |
| S1 | §4.1; §4.7 `Delivery`; §5.2 | nested capability kwargs everywhere; `sequenced={"series", "field"}`, `number_field` from it |
| S2 | §4.1 `FieldDef`; §5.2 | `Request.total` declared MONEY with `currency_field`; `RequestLine.amount` uses `"root.currency"`; `qty` with `unit_field="uom"` |
| S3 | §4.4; §5.2; §5.4 | the `unit` access field belongs to org; Asset's `assets.category` access field declared |
| S4 | §4.1 `Capability` table | column capabilities (`Owned`, `Hierarchical`) distinguished from behaviour-only ones |
| S5 | §4.2 `ConstraintCode`; §5.2, §5.3, §7.1 | declaration API for constraint codes |
| S6 | §4.5 `UnitHead`; §4.7 `Owner`; §5.3 `AssetTypeOut` | undefined names declared |
| S7 | §4.5 `StepDef`, `ApprovalGate`; §4.7 `NotificationType` | dataclass fields with defaults placed last |
| S8 | §5.2 | the example notification uses `{"email"}`; "inapp" is P2 |
| S9 | §5.3 | `AssetTypeUpdate`, an all-optional PATCH DTO |

## Changes in v9

v9 applies an independent review of L9 (§4.9 UI). L0–L8, including §8 rows 1–53, keep their approved meaning. §4.9 grows from a sketch into fifteen subsections (4.9.1–4.9.15), one per client duty that L4–L8 rely on. The only lower-layer touches are small hooks an L9 fix needs, marked "L8 touch" in the body and named in the Section column below: the `/app-config` and `/meta` ETag gains the actor id and the preferences version; `/app-config` carries `business_zone` and the currency registry; `/meta` answers a declared response model; a reveal route with one new error code; the CLI `export-messages`. String ids on the wire are not adopted (see the minor row on ids). The review's corrections to its own brief are adopted. Seven owner decisions are added to §8 (rows 54–60; row 60 from my own check) and were **decided 2026-12-07 as recommended** (v10, C25): the body follows the recommended option and labels each such place "pending owner decision §8 row N", read as decided.

| ID | Section | Change |
|---|---|---|
| B1 | §4.9.5 *Write rules*; §4.9.14; §7.1 L9 and Tests | `useRecordForm`: PATCH sends `version` plus dirty fields only; explicit `null` only where nullable; a mask token is never placed in form state or sent; 409 `record.stale` opens a review that keeps the user's edits; `FindingsDialog` resends the same body plus the user-confirmed `_acks` and `_reason`, never for BLOCK, never without a user action; `warnings[]` shown after success; submit gated on `isPending`; a Vitest test per rule. |
| B2 | §4.9.2 *Transport*; §4.9.14; §7.1 L9 and Tests | One `send`: `X-CSRF-Token` on unsafe methods; dispatch on `ProblemDetails.code` only; no 4xx retry; only 503 and `request.retry` retried, writes only with the same `Idempotency-Key` (one per user intent, from build step 6); 401 clears the cache and navigates once with a redirect loop guard, a dirty form gets a session-expired dialog, background requests never navigate; `correlation_id` shown; ESLint bans `fetch` and HTTP client libraries outside 9.2a. |
| B3 | §4.8 *Metadata caching* and `/app-config` (L8 touch); §4.9.3; §7.1 L8 | ETag adds the actor kind and id and the actor's preferences version (0 until preferences ship); L9 also fetches `/app-config` with `cache: "no-store"` on first load and after an actor change. |
| I1 | §4.9.3 *Session, actor and cache* | `BroadcastChannel` login/logout signal; `/app-config` revalidated on focus and visibility, a different actor → hard reload; forms bound to their actor at mount, `send` refuses a write from a stale actor; query keys rooted at the actor; cache never persisted; storage holds only the return path and a one-shot redirect marker. |
| I2 | §4.9.4 *Record client* | `recordClient(rt)`: typed generic client over `send` with shapes from shared OpenAPI components, for generic pages; module code uses the per-type SDK functions (pending §8 row 57). |
| I3 | §4.9.4 *Field metadata*; §4.8 route table `/meta` row (L8 touch) | `RecordTypeMetaOut`/`FieldMetaOut` declared on the server and generated into TypeScript; full member list: per-actor queryable uses, `q_fields`, operators, currency/unit/precision, required/nullable/`writable_on`, `editable_when`, sensitivity/masked/revealable, limits. |
| I4 | §4.8 route table and *Error codes* (L8 touch); §4.9.6 *Reveal*; §5.5; §7.2 build step 5 | `POST /{rt}/{id}/reveal` serving `FieldPolicy.reveal` (403 `field.reveal_denied`, 429 at the limit, `no-store`); explicit Reveal control; the value is never refetched (`staleTime: Infinity`, no focus refetch, no retry) and is dropped on navigation. |
| I5 | §4.9.7 *Lists*; §7.2 build step 11 | Typed URL search params; controls only for per-actor queryable uses; `!=` labelled "empty values excluded", `empty` separate; limits 20/500/3 and `q` ≤ 200 in the editor; "refine the filters" at the offset cap and on `query.limit`, keyset from build step 11; "10 000+" on `total_capped`, no total on keyset; `query.field_dropped` as a warning. |
| I6 | §4.9.8 *Time, money and numbers*; §4.8 `/app-config` (L8 touch) | Display zone = user zone, else business zone; INSTANT date filters send DATE strings and name the business zone; business-zone "today"; `valueAsDate` and `valueAsNumber` banned; MONEY via `Intl.NumberFormat.format(string)` with the currency's minor units; `/app-config` ships the currency registry and `business_zone`. |
| I7 | §4.9.10 *Styles under the CSP* | Playwright runs under the production CSP and fails on any violation; primitives that inject `<style>` are configured or replaced; a hash only for fixed text, never `'unsafe-inline'` (pending §8 row 58). |
| I8 | §4.9.10 *XSS rules* | Links only `http(s)`/`mailto`; `dangerouslySetInnerHTML` banned except the sanitizer-backed `Markdown`; `rel="noopener noreferrer"`; preview only for the inline allowlist, PDFs in a new tab (no framing under `frame-ancestors 'none'`); a browser check of PDF under `CSP: sandbox`. |
| I9 | §4.9.9 *Errors by code* | Code → page table: `record.not_found`/`route.not_found` → not found, `scope.action_denied` → forbidden, `feature.disabled` → unavailable, plus every 409 code and 401/422/429/500. |
| I10 | §4.9.11 *Language and accessibility* | WCAG 2.2 AA; jsx-a11y in CI; axe in Playwright; dialog focus trap and return; `aria-live` for toasts and findings; table and grid semantics with keyboard row selection; token contrast checked; 24 px targets. |
| I11 | §4.9.12 *Type gate and contract drift* | `tsc -b` on the real configuration, any `TS5xxx` fails, file-count floor; canary negative control must fail first; SDK, metadata types and catalog regenerated with `git diff --exit-code`; generated files never edited. |
| I12 | §3 diagram; §4.9.1; §6 frontend layout | `api` at 9.2a, `session` and `i18n` at 9.2b (siblings); sub-ranks compare by number, then letter. |
| I13 | §4.9.14 *Tests*; §7.1 Tests | Vitest (TST-05, P0) added to the MVP tests: renderers, form mapping, transport, `RouteGuard`, error states. |
| I14 | §4.9.13 *Client contracts for P1 surfaces*; §7.2 build steps 8, 9, 11 | Bulk (ids + versions or a spec, count re-checked at run, per-record acks and outcomes, 202 job progress); approval tab (`expected_version`, comment for reject and return, refetch); work queue (claim, 409 `work.already_claimed`, refresh, no retry). |
| M1 | §4.9.1 | TanStack Router with typed search params; lazy module routes split per module; deep links to lists, records, tabs and dialogs (UIX-02). |
| M2 | §4.9.1; §4.9 sketch | Overlays mount in one top-level layer under `document.body` (the Radix default). |
| M3 | §4.9.1; §7.2 build step 16 | Core flows at desktop and mobile widths (UIX-11, P0); a density preference with user preferences in build step 16. |
| M4 | §4.9.13 | Polling stops while the tab is hidden and refetches once on return (NTF-07). |
| M5 | §4.9.4 *Ids* | Not adopted as a wire change: ids are opaque strings in the client; an `IntKey` above 2^53 is out of reach for one organization; string ids stay a candidate for a later API version. |
| M6 | §4.9 sketch `Contribution` | `"public"` removed; no `permission` means any signed-in actor. |
| M7 | §4.9.7; §7.1 L9 | The MVP audit-log page shows the "refine the filters" message at the offset cap. |
| V6 (my check) | §8 row 60 | Reveal contradiction between §8 row 31 / §4.4 (holders read plain) and L4 `reveal()` / L9 Reveal control raised as owner decision row 60; UIX-14 in the PRD covers both layout density and the no-arbitrary-CSS rule, so both citations stand. |
| Brief corrections | §4.9.11 | Accessibility target is WCAG 2.2 AA (NFR-11), cited as UIX-11 (P0), NFR-11 (P1) and TST-11 (P1); the PRD has no separate accessibility ID series. External-recipient preview gets no L9 duty; template preview stays P2 (LOC-08, §8 row 42). |
| Sound (kept) | §4.9 | One `fieldRenderers` registry per kind; `defineRecordPage` slots, tabs and lines; data-only contributions; default tabs from kind and capabilities; DATE never via `new Date`, decimals as strings; `/meta` revalidated by ETag, cache cleared on logout and 401; ranks enforced by `layers.json`; the v7 pages. |
| Owner decisions | §8 rows 54–60; §4.8 CLI `export-messages` (L8 touch, row 54) | Client message catalog, RTL, zone indicator, generic record client, styles under the CSP, visual regression, reveal semantics (row 60 refines row 31). Decided 2026-12-07 as recommended (v10, C25). |

## Changes in v8

v8 applies an independent review of L8 (§4.8 HTTP and bootstrap). L0–L7, including §8 rows 1–48, keep their approved meaning. The only lower-layer touches are small hooks an L8 fix needs, marked "L0–L7 touch" in the body and named in the Section column below: `ActorKind.ANONYMOUS`, `PlatformConfig.environment` required, `PlatformConfig.trusted_proxies` and `PlatformConfig.http` in L0; `Definition.validate` in L1; three evidence indexes in L3; the REF read check and `field.ref_invalid` in L6; one guard-test exemption in §3. Install refusals that earlier versions described without a code now have one; the codes are names only and each refusal keeps its meaning. The review's brief corrections are adopted: the request pipeline keeps L6's sequence (parse the DTO, then authorize), and `version` travels in the body, never in `If-Match`. Five owner decisions are added to §8 (rows 49–53) and are **not decided**: the body follows the reviewer's recommended option and labels each such place "pending owner decision §8 row N".

| ID | Section | Change |
|---|---|---|
| B1 | §4.8 *Wire format*, *Route table*, *Request pipeline* step 6; §8 row 50 | `_acks` and `_reason` reserved and taken out with `version` before the DTO parse; install refuses DTO and action-input fields starting with `_`; `Idempotency-Key` header (`[A-Za-z0-9_-]`, ≤ 128); raw bytes read once, duplicate JSON keys refused, canonical body without `_acks` hashed; delete is `POST /{id}/delete` with `{version, _reason}` (pending §8 row 50); a Contact PATCH and CONFIRM-ack example. |
| B2 | §4.1 `Definition.validate` (L1 touch); §4.8 install step 3, *Install refusal codes*; §7.1 tests | `Definition.validate(catalog)` added; step 3 runs every capability and definition validator plus the catalog-wide checks; one table lists every install refusal code from L0–L8 with its checker; a test requires a failing fixture per code. |
| B3 | §4.8 install step 6a, *Transport* | `__Host-session` cookie (Secure, HttpOnly, SameSite=Lax) and `__Host-csrf` cookie for the header token; no CORS for the BFF, `allowed_origins` used for the `Origin` check and an exact API-key allowlist, `*` refused; `Cache-Control: no-store` on `/api`; CSP with `frame-ancestors 'none'`, `nosniff`, `Referrer-Policy`, HSTS in prod. |
| I1 | §4.8 *Route table*, install step 8 | Path converters typed by `id_type` (natural keys never start with `-`); collection routes on the reserved `/-/` segment; install refuses a duplicate (method, normalised path template). |
| I2 | §4.8 *Route table*, *Wire format* | One route per `Action`, operation ID `<module>__<name>__action_<id>`, body built from `Action.input`, Problem Details responses declared on every operation. |
| I3 | §4.8 *Request pipeline* step 9, *Unit of work owner* | An explicit owner wrapper, not a yield-dependency exit: render the body, commit in a shielded cancel scope, then respond; a commit failure is a Problem response, never a 2xx; `AuditSink.flush` in `finally`. |
| I4 | §4.8 *Exception handlers*, *Error codes* | Full handler table: Starlette 404 and 405, 401, 413, 415, the `PlatformError` family, `NeedsDecision` → 409 with `ack`, unique 409 / check 422 / foreign key 422 or 409, `QueryCanceled` → 503 `query.timeout`, deadlock and serialization → 409 `request.retry`; `type` = `urn:problem-type:<code>`. |
| I5 | §4.6 *Command flow* step 6 and *Error codes* (L6 touch); §4.8 *Exception handlers* | Every REF or TREE value set in a write passes `may(read)` on its target; missing and hidden targets give one identical 422 `field.ref_invalid`; a racing foreign-key violation maps to the same bytes. |
| I6 | §4.0 `ActorKind` (L0 touch); §4.8 *Route classes*, *Sign-in routes*, *API documentation*; §8 row 53 | `ANONYMOUS` actor (no roles, no keys, scope none) on public routes; `GET /auth/login` with `return_to` validated and kept in the server-side login state; logout is a CSRF-checked POST; `/metrics` only on an internal listener; docs admin-only in prod (pending §8 row 53). |
| I7 | §4.0 `PlatformConfig.http` (L0 touch); §4.8 *Limits and timeouts*; L3 touch: evidence indexes; §8 row 51 | JSON body 1 MiB, uploads streamed to `Files.stage` without `UploadFile`, handler timeout 30 s, per-UoW statement, idle-transaction and lock timeouts; security limits counted in PostgreSQL over existing evidence rows, generic rates at the proxy (pending §8 row 51); 429 `rate.limited` with `Retry-After`. |
| I8 | §4.0 `PlatformConfig.trusted_proxies` (L0 touch); §4.8 *Client address* | Forwarded headers read only from a trusted peer; the client is the right-most untrusted `X-Forwarded-For` hop; the one address for `SecurityEvent.ip`, `UserSession.ip` and limits. |
| I9 | §4.8 *Schema and readiness*, CLI; §7.1 tests | `migrate --check` in CI: upgrade an empty database, `alembic check` must be empty, readiness checks, downgrade and upgrade; `/health/ready` requires the database at head, the evidence triggers, partitions and partial indexes. |
| I10 | §4.8 *Processes and lifecycle*; §7.2 (the outbox and jobs build steps); §8 row 52 | `web`, `worker` and `scheduler` processes (pending §8 row 52); lifespan drain (not ready, in-flight requests, `spawn` drain, `JobWorker.shutdown`, `AuditSink`, engine dispose); deployment is migrate → seed → start. |
| I11 | §4.0 `environment` required (L0 touch); §4.8 *Production hardening*, *Install refusal codes* | `environment` has no default; prod refuses debug, a non-`https` `base_url`, a missing API-key pepper, a dev or mock issuer, embedded workers; every environment refuses `*` origins and a catch-all trusted proxy. |
| I12 | §4.8 *Metadata caching*; §4.9 9.2 | `/meta` and `/app-config` are `private, no-cache` with an ETag over catalog, settings version, permission-set hash, locale and features, 304 on match; unreadable or feature-off type → 404; readable types only; logout sends `Clear-Site-Data` and the SPA clears its query cache. |
| I13 | §4.8 *Request pipeline* step 5, install step 8 | A route's feature is the `requires_feature` of its permission's `PermissionDef`, checked before the body is read and before `authorize` (404 `feature.disabled`); an unknown feature key fails install. |
| M1 | §3 *Guard test*; §6 *Public-API rule* | Exemption: `bootstrap` (8.3) imports each package's `api` submodule directly; no other deep import is exempt. |
| M2 | §4.8 *`install()` steps* | `InstallError` lists every problem of the failing phase; phase 1 stops on a missing dependency or a cycle. |
| M3 | §4.8 *Route table* | Operation ID `<module>__<name>__<verb>`; install refuses module and record names containing `__`. |
| M4 | §4.8 `FieldError`, *Request pipeline* step 2 | `X-Correlation-ID` on every response; a client-supplied key in `FieldError.loc` cut to 64 characters, at most 50 errors. |
| M5 | §4.8 *Route classes* | An unknown `Connection` in a webhook path and a bad signature give the same 401 `integration.signature_invalid`, compared against a dummy secret. |
| M6 | §4.8 install step 9 | Install report adds replaced services, global metrics, external DTO fields, `UseWrite.WRITE` edges, the route table with class, permission and feature, and the hardening result. |
| V5 (my check) | §4.4 access-stack step 0 | Notes that `/metrics` is served on an internal listener, not as an app route. |
| Owner decisions | §8 rows 49–53 | API versioning, delete transport, rate-limit store, process model, docs in prod. Not decided. |

## Changes in v7

v7 applies an independent review of L7 (§4.7). L0–L6, including §8 rows 1–41, keep their approved meaning; the only lower-layer touches are small hooks an L7 fix needs, marked "L0–L6 touch" or "L8 touch" below: two fields on `PlatformConfig.mail` and one on `PlatformConfig.storage` in L0, and a third route class in §4.8 step 6. L7 is re-ranked into five ranks (7.1 `templates`, `files`, `search` · 7.2 `integration` · 7.3 `notify` · 7.4 `exchange`, `reports` · 7.5 `collaboration`). Seven owner decisions are added to §8 (rows 42–48) and are **not decided**: the body follows the reviewer's recommended option and labels each such place "pending owner decision §8 row N".

| ID | Section | Change |
|---|---|---|
| B1 | §4.7 *Output rule*, `NotificationType.params`/`data`, `DataLoader`, `Notifier`, *Notifications*, *Printing*, *Reports and metrics* | Params carry `RecordRef`s and NORMAL primitives only (install refuses PERSONAL or higher, `notify.params_sensitive`); data is re-loaded and masked as each recipient; rule "output for X is rendered as X" for mail, in-app, prints, exports and scheduled reports. |
| B2 | §4.7 `Renderer`, *Templates and rendering* | Jinja `ImmutableSandboxedEnvironment`, registered-only loader, no `safe` filter or `Markup`, 2 s / 1 MiB render caps, DTO-only data, PDF `url_fetcher` allowlist (`data:` and registered assets), CR/LF stripped from subject and headers, `href`/`src` scheme allowlist. |
| B3 | §4.7 `Files.download`, *Files* | `Content-Disposition: attachment` by default (inline allowlist: raster images, PDF), `nosniff`, `Content-Security-Policy: sandbox`, RFC 6266/5987 file name with CR, LF, quotes and slashes stripped; sniffed type stored, mismatch refused, `Attachable.media_types` allowlist. |
| I1 | §3 diagram and import rule; §4.7 heading and rank note; §6; §7.2 B13, B15 | L7 re-ranked: 7.1 templates (print rendering moved here), files, search · 7.2 integration · 7.3 notify · 7.4 exchange, reports · 7.5 collaboration; the integration core moves from B15 to B13 because the email channel is built on it. |
| I2 | §4.7 `Recipients.permitted`, *Notifications*, *Collaboration* | One check = ACTIVE ∧ feature ∧ step-2 read key ∧ `may(read)`, used by every channel, the digest, mentions, followers and the mention picker. |
| I3 | §4.7 `FileObject.owner_ref`, *Files* | Files with no parent record (exports, import reports and error files, report output, prints) are served to their owner only, with `RetentionClass("platform.files.output")` and an AuditLog row per download. |
| I4 | §4.7 `FileObject` refcount, `FileStoreTarget`, *Files* | Bytes deleted only by the retention target: refcount zero (live attachments + owner), older than N hours, never under a hold; orphan storage keys swept; removal only sets `removed_at`. |
| I5 | §4.7 `Scanner`, *Files*; L0 touch `PlatformConfig.storage.scanner` | Scan job moves `staged` → `ready`/`quarantined`; only `ready` is served; no scanner in prod fails install; `scanner="none"` only outside prod. |
| I6 | §4.7 `EmailChannel`, *Notifications*; L0 touch `PlatformConfig.mail.redirect_to`/`allow_domains` | No real send unless `environment == "prod"`; dev and test redirect everything or allow listed domains only, else nothing leaves; unit-tested. |
| I7 | §4.7 `Notifier`, `Delivery`, `NotificationPreference`, `NotificationType.max_recipients`, *Notifications* | Fan-out to one outbox row per (recipient, channel); `Delivery` unique (notification_id, recipient_kind, recipient_id, channel, kind) checked before the send; Message-ID = delivery id; preferences stored; daily digest job; per-type recipient cap. |
| I8 | §4.7 `NotificationType.external`, *Notifications* | External recipients by a declared EMAIL field: type permission checked as the initiator, fixed install-checked DTO rendered as the initiator, AuditLog row per send, environment guard (pending §8 row 44). |
| I9 | §4.7 `Searchable`, `GlobalSearch`, *Search* | NORMAL fields only (`search.field_sensitive`), no snippets; per type feature, read key and `visible_ids`; generated tsvector on the record's own table, no re-index on a unit move; outbox-fed index P3 only. |
| I10 | §4.7 `Exporter`, *Export and import* | One AuditLog row per export (spec hash, columns, row count, format, file id); inline 5 000 rows, job up to 100 000, above → `export.too_large`; result is an owned file. |
| I11 | §4.7 `ImportProfile`, `ImportReport`, `Importer`, *Export and import* | Byte and row caps, openpyxl read-only and `defusedxml`, owner-only expiring reports and error files, single-flight commit on `report_id`, code-only `import.key_conflict`. |
| I12 | §4.7 `Connection`, `OutboundHttp`, `Signer`, `WebhookSubscription`, `WebhookDelivery`, *Integration* | https only, resolved IP checked and pinned, no redirects, response cap; private targets only through an audited per-target `allow_private`; HMAC over `timestamp.body` with key id and two-secret rotation; delivery log; auto-disable. |
| I13 | §4.8 install step 6 (L8 touch); §4.7 `WebhookIn`, `Connection.service_identity_id`, *Integration* | New signature-authenticated route class: CSRF-exempt, body capped before reading, constant-time compare, secret per `Connection`, processing as its `ServiceIdentity`, never SYSTEM. |
| I14 | §4.7 `MetricDef.scope`, `PrintFormat.permission`, `Printer`, *Reports and metrics*, *Printing* | Reports and metrics under `DataFilter` as the viewer; group and sum only queryable fields; global metrics need their own permission and are listed in the install report; a print needs the format permission and `require(ref, "export")`. |
| I15 | §4.7 `Renderer`, `FileObject.source`/`source_version`/`template_revision`, `Delivery`, *Templates and rendering* | Prints pinned as `FileObject`s per reader, record version and template revision; deliveries record revision, record version and content hash; formatting only through `format_instant`, `format_date`, `format_money`, `plural`; naive datetimes and floats refused. |
| M1 | §4.7 `TemplateDef`, `Template`, `Rendered` | Code `TemplateDef` (P1); DB `Template` is a CONFIG `Record` with key, revision and draft/active (P2); `Rendered` holds subject, HTML and text parts. |
| M2 | §4.7 *Export and import* | Leading `'` on text cells starting `= + - @`, tab, CR or full-width variants; numeric cells stay typed. |
| M3 | §4.7 `Commentable`, *Collaboration* | Plain text or sanitized Markdown; `history=True`; `visibility` defined; mention picker filtered by `Recipients.permitted`; timeline deliveries admin-only. |
| M4 | §4.9 pages and component table; §7.2 B14 | `ImportWizard`, `ReportRunner` and `DashboardPage` added to L9. |
| M5 | §4.7 `Connection.last_error`, *Integration* | `last_error` passes `RedactionFilter`, ≤ 1 KB, with `last_error_code`. |
| M6 | §4.7 `NotificationType.channels`, *Notifications* | The `work` channel is dropped; human work is an L5 `WorkItem`. |
| V4 (my check) | §2.4 notifications row; §4.4 access-stack step 0, *Scope outside the request path* | L4 text aligned with L7: recipients via `Recipients.permitted`; scheduled reports authorized by initiator, rendered per recipient; step 0 names the signature-authenticated route class; §2.4 drops the `work` channel. |
| Priorities | §4.7 class table; §7.2 B13, B17; §8 rows 42, 48 | Template DB-editable with preview is P2 (LOC-07/08), code templates P1; INT-07 outbound webhooks stays P2 as a deliberate deviation from the PRD's P1 (pending §8 row 48). |
| Owner decisions | §8 rows 42–48 | Template source, file delivery, external recipients, scheduled report recipients, small-cell suppression, webhook payload, INT-07 priority. Not decided. |

## Changes in v6

v6 applies an independent review of L6 (§4.6). L0–L5, including §8 rows 1–36, keep their approved meaning; the only lower-layer touches are three small hooks an L6 fix needs, marked "L0–L5 touch" below: `bind_digest` next to `Ack` in L2, the `platform_scope_action` option read by `DataFilter` in L4, and `transition` comparing bound digests in L5. L6 is re-ranked into three ranks (6.1 `query` · 6.2 `services`, with `idempotency` inside services · 6.3 `actions`). Five owner decisions are added to §8 (rows 37–41) and are **not decided**: the body follows the reviewer's recommended option and labels each such place "pending owner decision §8 row N".

| ID | Section | Change |
|---|---|---|
| B1 | §4.6 *Queryable fields*, `ListQuery.queryable`, `QuerySpec`; §4.8 install step 3; §5.1 `ContactList` | `q`, filter, sort, group and total use only fields allowed by `ListUse` ∧ `may_query`, else 422 `query.field_not_queryable` (`q` silently leaves masked fields out); install refuses a PERSONAL-or-higher field in `default_sort`, presets or `applies`; the cursor holds only queryable sort values and the key. |
| B2 | §4.6 *Write DTOs and PATCH*, `WriteDTO`, `CommandService.update`; §4.8 install step 3; §5.1 `ContactUpdate` | Only `model_fields_set` applies; explicit null clears a nullable field (else 422 `field.required`); every C/U DTO is `extra="forbid"` (422 `field.unknown`); `version` required on Versioned types (422 `record.version_required`); install refuses system-owned fields in any C/U DTO. |
| B3 | §3 diagram and import rule; §4.6 heading and rank note; §4.8 `record_router` `/meta`; §6 layout | `actions` re-ranked to 6.3 (`idempotency` stays inside services at 6.2); `QueryService.meta()` carries no actions; L8 `/meta` merges `ActionCatalog.meta()` from 6.3. |
| I1 | §4.6 *Paging*, `SortKey`, `QuerySpec`, `ListQuery.max_offset` | Key field always appended as tie-breaker; NULLS LAST; expanded keyset predicate; `page` and `after` exclusive (422 `query.paging_conflict`); cursor carries a spec hash (422 `query.cursor_invalid`); offset depth ≤ 10 000, deeper needs keyset. |
| I2 | §4.6 *Filters and search*, `FilterRule` | `FilterRule` = L1 `Condition` via `compile_criteria`; per-kind operator allowlist (422 `query.op_not_allowed`); `q` escaped, length-capped and index-backed (install check); caps on filters, `in` values and sort keys (422 `query.limit`); per-list `statement_timeout` (503 `query.timeout`); INSTANT date filters in business-zone days (pending §8 row 38). |
| I3 | §4.6 *Command flow*, `RecordOut.warnings` | Written sequence: parse → authorize → idempotency → require + lock + version → field policy → apply set fields → checks → flush → post-image → audit; BLOCK returns every BLOCK finding; WARN findings come back in `warnings[]`. |
| I4 | §4.6 *Acknowledgements*, `ActionRequest.acks`; §4.2 `bind_digest`; §4.5 `transition`; §4.8 `FindingOut` | An ack is `bind_digest(finding, target)`, target = `<type>:<id>@<version>` or the create's request hash; per record in bulk. L0–L5 touch: `bind_digest` in L2; `transition` compares bound digests. |
| I5 | §4.6 *Idempotency*, `IdempotencyRecord`, `Idempotency`; §7.1 | Optional key on every write and custom action; insert first with `ON CONFLICT DO NOTHING` in the business UoW, `lock_timeout` → 409 `idempotency.in_progress`; hash over operation, path, target and body; success only; replay re-runs `authorize` + `require` and returns a fresh read; 24 h retention (pending §8 row 41); 422 `idempotency.unsupported` before B6; table of which mechanism applies where. |
| I6 | §4.6 `Action`, `ActionRun`, `CommandService`, *Actions* | Versions on record actions, `deactivate`, `reactivate` and `delete`; `applies` is `Criteria` compiled into `allowed_columns`; `run` typed as `(uow, entities, input, ack)`. |
| I7 | §4.6 *Bulk and select all*, `ActionRequest`, `ActionRunner`, `Outcome`, `Action.long_running`/`inline_max`; §7.2 B11 | `list` target re-runs a `QuerySpec` as the actor in one SQL statement (pending §8 row 40); inline cap 500, above it a job run as the initiator with chunked commits (pending §8 row 39); `per_record` = savepoint + post-image per row; `atomic` rolls back on the first BLOCK; `long_running` for single-record actions. |
| I8 | §4.6 *Loading and joins*, `ListQuery.loads`, `QueryService.loads` | Declared `loads` (selectinload); REF labels from one batched IN query per target under the data filter; install refuses an INNER JOIN to a Scoped table in `base()`; `page()` adds `_allowed` and the batched `StateMachine.allowed`. |
| I9 | §4.6 *Export and import*, `ListQuery.page(action=)`; §4.4 `DataFilter`; §4.7 `Importer`, `Exporter`; §7.2 B14 | `page(..., action="export")` reaches the data filter; the importer writes every row through `CommandService`. L0–L5 touch: `DataFilter` reads the `platform_scope_action` execution option (default `read`). |
| I10 | §4.6 *Counts*, `Page.total_capped` | Exact count under the data filter, capped at 10 000 (`total_capped`); never planner estimates; `total=None` on keyset pages (pending §8 row 37). |
| I11 | §4.6 `CommandService.reactivate`, *Deactivate and reactivate*; §4.8 routes; §7.1 | `reactivate(id, version, reason)` in the MVP; no generic undo: reversal is an L5 edge or `Reversible`. |
| M1 | §4.6 `QueryService.history` | History is keyset paged. |
| M2 | §4.6 `Action.target` | `Action.scope` renamed `target`, so it no longer reads like `scope_action`. |
| M3 | §4.6 `Action.confirm_code` | `confirm_key` replaced by a CONFIRM finding, so API clients get the same 409 prompt. |
| M4 | §4.6 *Filters and search* | `!=` and `not_in` exclude empty values; the filter UI says so and offers `empty` separately. |
| M5 | §4.6 *Saved views and layouts*; §7.2 B16, B17 | Stored specs and layouts re-validated at load; dropped fields reported as `query.field_dropped` warnings. |
| M6 | §4.6 *Error codes* | New L6 error-code table. |
| V3 (my check) | §4.0 `Finding.digest` comment; §4.3 retention list | Digest comment points to `bind_digest`; built-in retention list names module-contributed classes such as `platform.idempotency`. |
| Owner decisions | §8 rows 37–41 | List counts, INSTANT date-filter zone, bulk default and cap, select-all evaluation, idempotency retention. All pending. |

## Changes in v5

v5 applies an independent review of L5 (§4.5). L0–L4, including §8 rows 1–32, keep their approved meaning; the only lower-layer touches are small hooks an L5 fix needs, marked "L0–L4 touch" below. L5 is re-ranked into three ranks (5.1 `workflow` · 5.2 `numbering`, `work` · 5.3 `documents`, `approval`) so every implementation can import the workflow protocols it implements. Four owner decisions are added to §8 (rows 33–36) and are **not decided**: the body follows the reviewer's recommended option and labels each such place "pending owner decision §8 row N".

| ID | Section | Change |
|---|---|---|
| B1 | §4.5 *Gate and edges*, `ApprovalGate`, `Approvals.decide`; §4.6 `actions_from_machine`; §5.2 | `ApprovalGate` names `approve_edge`, `reject_edge`, `return_edge`, `recall_edge` (same src, install check); a direct `transition` of a gated edge while a round is open → 409 `approval.pending`; only `Approvals.decide` fires the edge, as the deciding actor; `allowed()` and actions show the decide action. |
| B2 | §4.5 `Edge`; §5.2 | `Edge.permission` is required; `UseWrite.WRITE` is the explicit fallback to `RecordType.write`, listed in the install report; the Request example gives every edge a key. |
| B3 | §4.5 *Lock while pending*, `StateLock`, `Lockable`; §4.2 commit algorithm (rank 20 wording) | A gate's src state is locked for the record and its PartOf children; `decide` takes `expected_version` (409 on mismatch); unlocking a gate-approved state is an `unlock_edge` that voids the decided instance. L0–L4 touch: rank-20 wording names PART children. |
| I1 | §4.5 *Concurrency and retries*, `transition`, `TransitionLog`, `ApprovalInstance`, `ApprovalDecision`; §7.2 B6/B11 | `transition`/`decide` take `expected_version` + `idempotency_key`; record (and instance) locked `FOR UPDATE` first; non-final decisions bump only the instance's own `version`; unique (instance_id, round, seq, actor_id); `IdempotencyRecord` moved from B11 to B6. |
| I2 | §3; §4.5 `EdgePolicy`, `TransitionHook`, `EdgeAuthority`, `WorkItemOpened`/`WorkItemClosed`; §6 | Protocols declared in workflow (5.1); numbering and work move to 5.2, documents and approval to 5.3, all register implementations at `install()`; hooks run inside `transition`'s UoW before the post-image check; work emits two DomainEvents for L7. |
| I3 | §4.5 *Work items*, `WorkItem`, `WorkItems.claim`, `queue` | Items store (machine, state) and are cancelled structurally on any transition out of that state and on delete/deactivate; CHECK exactly one assignee; conditional-UPDATE claim (WFL-04); `queue()` joins `visible_ids`. |
| I4 | §4.5 *Approvers*; §4.4 AssigneeGrant note | Holders resolved when a step activates, stored on its work items, re-checked at decide; a re-resolve job on role, membership and user status changes; empty set → `approval.no_approver` item, never auto-passed; holders ∩ approve key and scope. L0–L4 touch: AssigneeGrant note (pending §8 row 33). |
| I5 | §4.5 *Skip and SoD*, `SoD` | Skip only when the same person approved an earlier step of the same round, never for the initiator and never satisfying `not_initiator`; SoD reads the latest occurrence of edge A; delegates accepted only through `Delegation(scope="approvals")` naming the approve key. |
| I6 | §4.5 *Rounds*, `ApprovalInstance` | `round` column; unique (record_type, record_id, gate) WHERE status = 'open'; "return resumes at the returning step" replaced (pending §8 row 34). |
| I7 | §4.5 *Numbering*, `NumberSeries`, `NumberCounter`, `NumberService` | Counter key (series, period, partition) upserted with `ON CONFLICT … RETURNING`; NO_REUSE in its own short transaction; GAPLESS in the posting UoW under `FOR UPDATE`; install refuses `reset` without its date token; `date_field` (pending §8 row 35). |
| I8 | §4.5 *Money conditions*; §5.2; §4.1 `Criteria` row, §4.2 `compile_criteria` | A MONEY condition takes a `Money` value and compiles to currency equality plus amount comparison; install refuses a bare number; a gate is fail-closed for an uncovered currency; the instance snapshot pins `when`, definition and override versions. L0–L4 touch: `Criteria` invariant and `compile_criteria` comment. |
| I9 | §2.2; §4.5 `Totals`, `DocumentFlow`; §4.2 commit algorithm; §4.4 *Integrity reads*; §5.2; §5.5 | `Totals` capability recomputed at a new rank-25 `before_flush` hook, quantized, never client-writable; `open_amount`/`link` count every link under `uow.integrity` after locking the source row. L0–L4 touch: rank 25 in the commit algorithm, `DocumentFlow` on the integrity caller list. |
| M1 | §4.5 `StateMachine.allowed` | Async and batched through `allowed_columns`. |
| M2 | §4.5 `transition`; §4.2; §4.6 | `transition` takes an `Ack`; `Ack` is declared in L2 next to `Check` (workflow cannot import L6) and re-exported by services. L0–L4 touch: one data class in L2. |
| M3 | §4.5 `TransitionLog` | Carries `record_version`, `ack_digests`, `idempotency_key`; a create row (src NULL) gives timelines and the initiator lookup a start. |
| M4 | §4.5 `StateMachine` | `terminal` = no outgoing edges, checked at install; a reopen is an edge from a non-terminal state or a `Revisioned` amendment. |
| M5 | §4.5 `StateMachine.import_status` | A create with a non-initial status is refused; Sourced import, replay or migration sets historical status through an audited, privileged path. |
| M6 | §4.5 `Lockable`; §5.2 | `locked_when` maps machine → states. |
| M7 | §4.5 `Approvals.decide` | Comment required for reject and return (WFL-02); recall only by the initiator before the round's first decision. |
| M8 | §4.5 tables | PRD citations: NTF-06 dropped from `WorkItem`; CRUD-12 dropped from `FlowRule` (PRV-09 kept); `Reversible`/`Revisioned` cite DAT-03 and AUD-09 instead of DAT-12. |
| V2 (my check) | §1 rule 7; §4.4; §5.5; §8 rows 24–32 note | Rule 7 names its two own-transaction exceptions (AuditSink, NO_REUSE counter). `UserRole`, `RolePermission`, `Membership` and `User` status changes emit `AccessChanged` DomainEvents (rank 3.1 events) so the approver re-resolve job (§4.5) can subscribe. §5.5 numbering row covers `assign_on`. The L4 note now reads as decided. |
| Owner decisions | §8 rows 33–36 | AssigneeGrant scope, return and re-submit, number period date, P1 approval scope. All pending. |

## Changes in v4

v4 applies an independent review of L4 (§4.4). L0–L3 keep their approved meaning; the only lower-layer touches are the small hooks an L4 fix needs, marked "L0–L3 touch" below. Nine owner decisions are added to §8 (rows 24–32) and are **not decided**: the body follows the reviewer's recommended option and labels each such place "pending owner decision §8 row N".

| ID | Section | Change |
|---|---|---|
| B1 | §4.4, §7.1 | `RolePermission(role_id, key)` added (unique pair, audited with history, SecurityEvent `role_changed`); "direct grants" dropped from step 2 (AUT-12 stays P2, undesigned). |
| B2 | §4.4, §4.8, §7.1, §7.2, §8 row 2 | `UserSession` + `Sessions` (id rotation, idle/absolute expiry, logout, revoke on status change) and `Csrf` designed; in the MVP; session list page (IAM-12) in B15. |
| B3 | §4.4 *Trees in scope*; L2 `Owned`, `Scoped`; §5.1, §5.2, §5.4 | TREE access fields store the node id and descendants are resolved in SQL; `owner_unit_path`/`unit_path`/`category_path` removed; stamped path kept as the rejected alternative (pending §8 row 25). L0–L3 touch: `Owned` columns, `Scoped` example. |
| B4 | §4.4 *Combination formula*, *Truth table* | Formula written out (role-local restrictions, global `everyone` restrictions, assignee and record grants, empty sets, unmapped fields, non-Scoped types, actions imply read); 14-row truth table and a property test (pending §8 row 24). |
| I1 | §4.4 identity | One `UserStatus` machine invited→active↔suspended→deactivated, `active` derived; `User` uses `IntKey`. |
| I2 | §4.4 *Administration guards*, §4.8 CLI | `GrantGuard`: grantor holds every key, privileged keys need `access.grant_privileged`, editing a held role = self-grant; last administrator defined and checked on five paths; `create-admin` bootstrap CLI (IAM-10). |
| I3 | §4.4 identity | `ApiKey` (unique prefix, HMAC hash with pepper, two-key rotation, expiry, revocation, `last_used_at`); scopes ⊆ allowlist; `PrincipalRef(kind, id)` defined; invalid keys rate-limited (SEC-08). |
| I4 | §4.4 *Integrity reads*; L2 `UnitOfWork.integrity` | Unfiltered `exists`/`count`/DML that never return rows, skipped by every statement filter; caller list in the architecture test. L0–L3 touch: L2 `integrity()`, `IntegrityReads`. |
| I5 | §4.4 *Post-image check*, step 3b | `check_post_image` after flush; 403 `scope.write_out_of_scope` and rollback; owner reassignment included. |
| I6 | §4.4 *404/403 contract*; §4.5 `Edge`; §4.6 `Action` | 404 only when not readable, 403 when readable but not allowed; write/export imply read; `scope_action` on `Edge` and `Action`; `transition` calls `require`; identical bytes spelled out (pending §8 row 30). |
| I7 | §3, §4.1, §4.2, §4.4, §4.5, §6 | SoD moved to workflow 5.1; `StatementFilter` and `OwnerUnitResolver` protocols at L1; `ActorResolver` implemented by access; `RuleMatch` defined. L0–L3 touch: two L1 protocols, `UnitOfWorkFactory(statement_filters=…)`, the `ActorResolver` comment. |
| I8 | §4.4 *Delegation* | Persisted, audited record; keys required; delegated ∩ delegator's current keys, delegator ACTIVE; delegator's scope; `on_behalf_of` only when the delegated path matched; SoD checks both (pending §8 row 29). |
| I9 | §4.4 *Field policy* | Mask tokens refused on write; no query on masked fields without reveal (`may_query`); masking on every output; reveal does `may(read)`, is rate-limited, one AuditLog row (pending §8 row 31). |
| I10 | §4.4 *Scope outside the request path*; §4.7 notify row | Per-recipient `may(read)`, else `Delivery.decision=not_permitted`; SYSTEM scope is `all`; system jobs produce no unfiltered user-facing output; exports and reports run as the initiator. |
| I11 | §4.4 *Trees in scope*; L2 `Hierarchical`; §8 row 4 | Delimiter-bounded range on a `COLLATE "C"` path (or ltree `<@` with GiST); no `LIKE :param`. L0–L3 touch: `Hierarchical` path collation and query shape. |
| I12 | §4.4 *NULL semantics*; L2 `compile_criteria` | NULL never matches except `empty` in SQL and `admits()`; restriction over NULL keeps nothing; `Owned` create without a primary unit refused. L0–L3 touch: `compile_criteria` comment and invariant. |
| I13 | §4.4 org | `Membership` audited with history and one current primary (exclusion constraint); `OrgUnit.deactivate` refused while in use unless `move_to` (ORG-05/07). |
| M1 | §4.3 `AuditSink` row, §4.4, §7.1 | Every 403 leaves one `denied` AuditLog row; a privileged 403 also a `SecurityEvent`. L0–L3 touch: wording of the §4.3 contract test (it contradicted the `SecurityEvent` row). |
| M2 | §4.4 *Security events* | Kinds for login success, logout, status changes, API key create/rotate/revoke/invalid, delegation, bypass. |
| M3 | §4.4 step 0, §4.8 step (6) | Authentication is one global dependency with an explicit public-route list. |
| M4 | §4.4 *Statement coverage* | Core `select(table)` and `text()` covered by FROM inspection or refused; install refuses aggregate `expr`s over Scoped types. |
| M5 | §4.4 `allowed_columns` | `_allowed` computed as columns of the list query. |
| M6 | §4.4 `RuleMatch`, `Explain` | Rule ids and booleans only; rows only if the admin may read them; every call audited. |
| M7 | §4.4 `ResourceGrant` | Persisted, sharer re-checked at use, revocable, audited, inside global restrictions. |
| M8 | §4.4 (end) | AssigneeGrant widening by role or unit assignees documented. |
| M9 | §4.2 `Scoped` row, §7.1 | `Scoped` (declaration) in the MVP because Contact is Scoped; MVP also carries `OrgUnit` table and `Hierarchical` columns for Contact's `unit_id`. |
| V1 (my check) | §4.3 `SecurityEvent`, `ChangeSet`; §5.1 `TransitionLog`, `ApprovalDecision`; §4.7 `IdempotencyRecord`; §8 row 3 | `actor_kind` stored next to every `actor_id` (users and services share the id space, I3); §8 row 3 now says scope checks run in SQL, matching §4.4. |
| Owner decisions | §8 rows 24–32 | Combination rule, tree storage in scope, revocation latency, provisioning, system admin role, delegation scope, 403 vs 404, PERSONAL display, MVP L4 scope. All pending. |

## Changes in v3

v3 applies an independent review of L3 (§4.3) with its knock-on changes in §3, §4.0, §4.1, §4.2, §6, §7 and §8. A finding not adopted in full carries a "Reviewer note — not adopted because …" where it applies. Nine owner decisions are written into §8 (rows 15–23); the design follows the reviewer's recommendation by default.

| ID | Change |
|---|---|
| B1 | L3 split into 3.1 `i18n`, `settings`, `events`, `observability` · 3.2 `auditing`, `history` · 3.3 `outbox`, `inbox`, `jobs` · 3.4 `retention` (§3, §4.3, §6). `observability` (logging, metrics; I12) is added to 3.1 so every L3 package can use it. |
| B2 | `uow.items` is `dict[str, list]` of append-only lists; `savepoint()` marks and truncates all of them; a generic before-commit round loop runs until no hook has unread entries. `EventBuffer` removed (now `items["events"]`); non-list items refused; the outbox wake is `pg_notify` (§4.1, §4.2). |
| B3 | `AuditSink`: failure and security records written after commit or rollback in its own short transaction on a separate connection; success audit stays in the UoW; contract test "a 403 leaves one SecurityEvent row"; in the MVP (§4.3, §7.1). |
| I1 | Rank 50 is a sync `after_flush` accumulator into `items["events"]`; the final step asserts no unread entries, else `uow.event_loop` (§4.2). |
| I2 | Only events with a registered async subscriber become outbox rows; per-UoW event cap `uow.too_many_events` (§4.3). |
| I3 | `DomainEvent` and `OutboxMessage` metadata added; the worker derives `origin=OUTBOX`, causation = message id (`derive` gains `causation_id`, §4.0). |
| I4 | `OutboxTopic(Definition)`, `RetryPolicy` with classifier, seven statuses, short-transaction claim, terminal `not_permitted`, `parked`, permissioned replay (§4.3). |
| I5 | Unordered by default; `ordered=True` claims only the oldest unsent message per `ordering_key` (§4.3). |
| I6 | Inbox: `accept()` = `INSERT … ON CONFLICT DO NOTHING` in its own transaction; processing is a job; payload owned by the inbox with sensitivity and size cap; five states; retention rule (INT-14) (§4.3). |
| I7 | Jobs: single flight by unique partial index (advisory locks removed, also §8 row 6); `ScheduleState`; new `JobRecord` columns; `QueueDef` concurrency; success in the handler's UoW; cooperative cancel; SIGTERM drain (§4.3). |
| I8 | `ActorResolver` protocol at L1, implemented by identity; `job.actor_inactive` / `job.not_permitted` terminal, no retry (§4.1, §4.3). |
| I9 | Mandatory DB trigger on `AuditLog`, `SecurityEvent`, `ChangeSet` (DELETE only under `platform.purge`); monthly partitions purged by drop; PRV-05 erasure as owner decision 20 (§4.3, §8). |
| I10 | `keep: timedelta | None`; `RetentionTarget` protocol at L1; hold coverage of a ref's parts, attachments, ChangeSets, AuditLog rows; precedence spelled out (§4.3). |
| I11 | Settings version row checked once per UoW; `effective()` returns stored/running/pending_restart; `set()` audits masked old/new (CFG-06); `scope="user"` dropped (CFG-08, P2). Partly not adopted: see the Reviewer note in §4.3 on `UserPreference`. |
| I12 | Structured logging with redaction (AUD-01) in 3.1 and the MVP; AuditLog citation narrowed to AUD-03..07; backlog metrics (INT-12, OPS-07/08, AUD-12); Outbox/Inbox/Jobs admin page (B2/B3); PRV-04 noted; ICU MessageFormat with typed params; CI test for `en` entries of every code. Partly not adopted: see the Reviewer note on "via Babel". |
| Minor | `read=` on the three evidence types (ChangeSet follows its parent); AuditLog gains `causation_id`, `actor_name`, `on_behalf_of_name` and loses `at`; SecurityEvent `ip`/`user_agent` PERSONAL with class `platform.security`; ChangeSet value cap with hash, `safe_meta` ≤ 4 KB; one ChangeSet per record per UoW; `pg_notify` + polling; leases and `run_at`/`available_at` against DB `now()`; `every=` absolute, `cron` wall-clock in `ScheduleDef.zone`; rank-60 handlers limited to invariants. |
| Owner decisions | §8 rows 15–23: out-of-band audit, tracing, tamper evidence, ordering, delivery semantics, erasure, settings invalidation, job queues, MVP L3 scope. |

## Changes in v2

v2 applies an independent review of v1. Each finding is listed with what changed; a finding not adopted keeps the v1 text and carries a "Reviewer note" where it applies.

| ID | Change |
|---|---|
| B1 | Time model: `DATETIME` replaced by `INSTANT`, `DATE`, `TIME`, `LOCAL_DATETIME` (§4.1 *Time model*); `business_zone` and `Locale.zone` required and validated; `Clock.today()` in the business zone; zone-correct date filters and grouping with a guard; `to_instant()`; `ScheduleDef.on_gap/on_fold`; tzdata pinned; `FieldDef.zone_field`; naive-column refusal at install; DB session `TimeZone=UTC`. |
| B2 | `SessionHook`, `RouteSpec`, `CatalogView`, `SeedContributor`, `NavItem` declared at L1; implementations stay higher (§3, §4.1). |
| B3 | `savepoint()` marks and truncates the event buffer and `items` (events, acks, outbox wake flag); test added (§4.2, §7.1). |
| B4 | Commit algorithm written out with a bounded drain loop; ranks 10–40 sync flush-time, 50–70 async before-commit; a UoW refuses use after a flush error (§4.2). |
| B5 | `AppendOnly` and built-in `RetentionClass("keep_forever")` in the MVP. `Versioned` moved to P0 (chosen over a conditional root bump: the MVP already declares `Versioned` on Contact, lists a 409 contract test and needs `PartOf`; a conditional bump would leave PART edits unguarded). |
| I1 | `spawn(coro, *, ctx)` runs in a fresh `contextvars.Context()`; the UoW is never held in a contextvar (§4.0). |
| I2 | `JobRecord` gains `actor_snapshot`, `correlation_id`, `causation_id`; permissions resolved at run time (§4.3). |
| I3 | Only the UoW owner commits; a nested UoW joins or raises; services never commit (§1 rule 7, §4.2, §4.6). |
| I4 | `expire_on_commit=False`, `lazy="raise"` default, every get through `RecordAccess.may` or `populate_existing`, connection `TimeZone=UTC` (§4.2, §4.4). |
| I5 | `Versioned`: explicit compare before mutation, `version_id_col` kept for the race window, PART edits carry the root's version (§4.2). |
| I6 | `FieldError` without input values; constraint-name → code table; params are allowlisted primitives; secrets `SecretStr`/`SecretRef` with masked repr; `RequestValidationError` overridden (§4.0, §4.2, §4.8). |
| I7 | Out-of-scope findings carry a code only; finding params pass the field policy; history reads mask PERSONAL and higher (§4.4). |
| I8 | `Placeholder` enum replaced by `PlaceholderDef(Definition)` registered by higher packages; L1 keeps the key string (§4.1, §4.2). |
| I9 | Currency registry, one rounding mode, named quantize points, no cross-currency/unit arithmetic, `NUMERIC(p, s)` per kind, PERCENT = 0–100, decimals as JSON strings, `UnitConverter` protocol (§4.1 *Exact values*). |
| I10 | Registries and collected record classes live in a `Catalog` returned by `install()`; tests can install twice with their own `MetaData` (§4.1, §4.8). |
| I11 | `may()` runs SQL; `admits()` only for unflushed rows; single-evaluator rule stated (§4.4). |
| Minor | Kinds no longer used as base classes (`kind=RecordKind.LOG`); `@classmethod` added; `RecordType.write = None`; `PermissionDef` (L4) and `SettingDef` (L3) placed in their layers in §7.1; one `Origin` enum for execution origin, data provenance renamed `provenance`; Alembic `naming_convention`; CHECK constraint from each `StateMachine` (DAT-06); inbound correlation id validated; `ctx.clock` read once per UoW; `Ack` bound to a finding digest. |
| Minor (not adopted) | "Criteria priority is P2 (AUT-14)": kept at P1, see the Reviewer note under the §4.1 table. |

## 1. Purpose and principles

**Purpose.** A developer declares what a record *is* (kind, capabilities, fields, permissions); the platform supplies what is the same in every business application: API routes, list/form/detail pages, audit and history, permissions and data scope, numbering, lifecycle and approval, files, events, jobs and notifications. The developer writes only business rules.

**Design rules.**

1. **No business in the base.** Platform packages import no module; record types, permission keys, table names and URLs are passed in. Examples live only in tests and docs.
2. **Classify, then compose.** Each record type declares one **kind** (`MASTER`, `CONFIG`, `DOCUMENT`, `ENTRY`, `LOG`, `PART`, `READ_MODEL`), a rule set checked at `install()`, not a base class. Behaviour comes from **capability mixins**. Inheritance depth is one: `Record` + mixins + `Base`.
3. **Key-agnostic.** No base class declares a primary key; each entity picks `IntKey`, `UuidKey` or a natural key. Cross-record pointers are `RecordRef(type, id: str)`.
4. **One definition, many uses.** One `FieldDef` per field feeds lists, filters, `/meta`, forms, export/import, history, sensitivity and access conditions. Pydantic DTOs stay explicit (API-02); a guard checks DTO ⊆ FieldDefs; FieldDefs never generate a writable DTO.
5. **The status column is the truth.** A state machine owns the legal edges; approval, locking, posting and separation of duties are **policies on edges** and never add hidden states.
6. **Deny by default, on the server.** New operations have no access; the access stack narrows in a fixed sequence (§4.4); the UI renders only what `/meta` and per-record `_allowed` offer and is never the only gate.
7. **One unit of work; side effects after commit.** Features attach to the UoW as ranked session hooks (the UoW knows no feature). Irreversible effects leave through the outbox after commit, with permission re-checked at send time. Only the UoW owner (router dependency, job runner, CLI) commits; services and nested units never do. Three declared exceptions use their own short transaction: out-of-band security/failure records (`AuditSink`, §4.3), NO_REUSE number counters (§4.5), and `Inbox.accept` (§4.3: the deduplication row commits before any processing; v10, C10); none of them runs business rules.
8. **Evidence is append-only.** Audit logs, history, transitions, approval decisions, ledger entries, deliveries and security events; corrections are new rows.
9. **Explicit registration.** Each module hands a frozen `Module` manifest to `install(app, modules, config)`; registries freeze; a broken declaration stops startup with the full list of problems. No import side effects, no plugin engine (FND-01, FND-12).
10. **Ordinary composition, enforced layers.** FastAPI dependencies, SQLAlchemy 2 async sessions, plain classes. No DI container, custom ORM or generic repository (PRD §3); `ListQuery` is a read adapter only. Layers import downward only, enforced by a test (§3).
11. **Contracts are generated.** OpenAPI from FastAPI with stable operation IDs, a generated TypeScript SDK, RFC 9457 Problem Details with stable codes.
12. **Instants are UTC; dates are dates.** Time is stored as one of four declared kinds, shown in an IANA zone, never with a fixed offset (§4.1). Exact values are `Decimal` on the server and strings on the wire.

## 2. Concepts evaluated

Verdicts: **Accept** = in the core design; **Defer** = designed as a hook, built only when a real use exists; **Reject** = not in the core.

### 2.1 Record kinds

| Concept | Verdict (P) | Reason | Reference |
|---|---|---|---|
| Kind as an install-time rule set | Accept (P0) | One word tells guards, UI and access what is legal: delete or not, numbered or not, editable after a lock or not | D365 TableGroup; FRAPPE `is_submittable`/`istable`/`issingle` |
| `MASTER` (long-lived reference data: Contact, Asset) | Accept (P0) | Deactivate rather than delete; referenced by documents; picker and import | D365 Main; ODOO `active` models |
| `CONFIG` (code tables: AssetType) | Accept (P0) | Small admin-maintained lists with a generic config page; different from settings | D365 Group; FRAPPE DocType for setup data |
| Settings (typed key/value singletons) | Accept (P0), **not a kind** | A setting is a definition plus a value, not a row type; separate subsystem (CFG-02) | FRAPPE Single; ABP setting management |
| `DOCUMENT` (header, number, lifecycle, optional lines) | Accept (P1) | The most common business shape: numbered, stateful, lockable, approvable | D365 TransactionHeader; FRAPPE submittable; ODOO move-style models |
| `ENTRY` (ledger row, append-only) | Accept (P1) | Quantities and amounts are corrected by new entries, never by updates | ODOO move lines; FRAPPE ledger entries; D365 transaction tables |
| `LOG` (event or evidence row) | Accept (P0) | Append-only, retention class, no history of itself (AUD-10) | ABP audit logs; all six |
| `PART` (child row of an aggregate) | Accept (P0) | Access, version and lifetime follow the parent | SF master-detail; FRAPPE child tables; ABP aggregate parts |
| `READ_MODEL` (view or computed row) | Accept (P1) | Listable and exportable, never written | D365 views; ODOO `_auto = False` models |

### 2.2 Capabilities (mixins)

| Capability | Verdict (P) | Reason | Reference |
|---|---|---|---|
| `Audited` (created/updated at and by) | Accept (P0) | DAT-05 provenance on every mutable record | ABP FullAuditedEntity; BPZ |
| `Versioned` (optimistic concurrency) | Accept (P0; raised from P1 by v2 review item B5) | DAT-11: stale writes return 409, never overwrite | ABP concurrency stamp; D365 RecVersion |
| `Deactivatable` (`active`) | Accept (P0 for MASTER/CONFIG) | Retire without delete; hidden from pickers by default | BPZ IPassivable; ODOO `active` |
| `SoftDeletable` | Accept, dormant (P1) | DAT-12; restore and hard-delete policy are defined with its first user | ABP ISoftDelete; SF recycle bin |
| `Owned` (owner user and owner unit) | Accept (P1), optional per type | Basis for "own / my unit / all" access depth | D365 owner + owning business unit; SF owner; ODOO `user_id` |
| `OrgScoped` as its own mixin | **Reject** | Replaced by `Scoped(access fields)`. An owner unit is just one access field among others | (D365 BU and BPZ OU are subsumed) |
| `Scoped` (maps columns to access fields) | Accept (P1; declaration P0 since v4, M9) | One row-access mechanism for every dimension (DAT-13, ORG-04) | FRAPPE User Permissions; SF criteria sharing |
| `Hierarchical` / `Classified` (tree; file under a tree) | Accept (P1) | ORG-01/05; also any category tree | FRAPPE `is_tree`; ODOO `parent_path`; BPZ OU code |
| `Taggable` | Accept (P2) | Cheap, generic and filterable | ABP CMS Kit tags; FRAPPE tags; ODOO tags |
| `Extensible` (declared custom fields) | Defer (P2) | CRUD-13: typed, declared extra fields only; never auto-mapped into DTOs | ABP object extensions; FRAPPE Custom Field; SF custom fields |
| `Attachable` | Accept (P1) | FIL-01/05: one file store and one link table, not a table per type | ODOO `ir.attachment`; SF ContentDocumentLink; FRAPPE File |
| `Commentable` / `Followable` | Accept (P2); the read-only **timeline is P1** | NTF-04: a comment and follower model per record | ODOO `mail.thread`; SF Chatter; D365 notes |
| `Sequenced` (number series) | Accept (P1) | Business numbers with year reset and a declared gap policy | ODOO `ir.sequence` (standard / no_gap); D365 number sequences; FRAPPE naming series |
| `Lockable` | Accept (P1) | No edits once a document is committed, except an allowlist | FRAPPE docstatus 1; ODOO posted + lock dates |
| `Totals` (header totals from PART lines; v5) | Accept (P1) | A header total computed from its lines on the server, never typed by a client | FRAPPE child-table totals; ODOO computed totals |
| `Postable` | Accept (P2) | Document writes ENTRY rows in one transaction | D365 posting; ODOO post |
| `Reversible` | Accept (P2) | Cancel after post writes opposite entries plus a link; never deletes | ODOO reversal; FRAPPE cancel |
| `Revisioned` (amend as a new revision) | Accept (P2) | Exactly one current revision per chain | FRAPPE `amended_from` |
| `Approvable` | Accept (P1) as an **approval gate on an edge**, not a column mixin | WFL-02..05; the gate is declared in the manifest | SF approval processes; D365 workflow; FRAPPE Workflow |
| `Translatable` (per-language record values) | Defer (P3) | Needed only for multilingual master data; message keys cover the UI (LOC-01) | ABP multi-lingual entities; ODOO `translate=True` |
| `Sensitive` | Accept (P0 mask and reveal, pending owner decision §8 row 61; P2 write) as a **FieldDef attribute**, not a mixin | PRV-01: classification, masking, audited reveal | SF field-level security; ABP |
| `Sourced` (external id + provenance) | Accept (P1) | DAT-04 "preserve external identifiers"; idempotent intake | SF External ID; D365 data entities |
| `AppendOnly` | Accept (P0; needed by LOG in the MVP, v2 review item B5) | ENTRY and LOG immutability in a flush hook, plus an optional DB trigger | ABP audit; ODOO posted lines |

### 2.3 Definitions, application and behaviour

| Concept | Verdict (P) | Reason | Reference |
|---|---|---|---|
| `FieldDef` (one field definition for every use) | Accept (P0) | Removes parallel field lists in lists, forms, export, history and access | FRAPPE DocField; ABP module entity extensions |
| CQS services (`QueryService`, `CommandService`) | Accept, light (P0) | FND-04: two base classes; no mediator, bus or handler-per-command | ABP application services |
| Actions (record, bulk, list; edges as actions) | Accept (P1) | CRUD-08, DAT-14: per-record outcomes; one action bar | D365 action pane; ODOO server actions |
| Check severity (`BLOCK`, `REASON`, `CONFIRM`, `WARN`) | Accept (P0) | "Allow with a reason" recurs in every domain; acknowledgements are audited | SF validation rules; FRAPPE `validate` (block only), here widened |
| State machine with policies on edges | Accept (P1) | WFL-01: legal edges in code; approval, lock and SoD attach to edges | FRAPPE Workflow transitions; D365 business process flows |
| Configurable workflow engine (BPMN, designer) | Reject (P3) | WFL-08 and the PRD non-goal; code graph plus data overrides instead | — |
| Work items (assignable task, work queue) | Accept (P1) | WFL-04: one table and one queue page for all human work | D365 activities; FRAPPE Assign To; ODOO activities |
| Document flow (typed links between documents) | Accept (P1 links and Related tab; P2 carried quantity/amount) | A recurring need: where a document came from, what fulfils it, how much is still open | D365 related documents; ODOO `origin` |
| Exception queue (record needs a person, with a reason code) | Accept (P2) | A uniform "needs attention" list instead of ad hoc flags | ODOO activity exceptions |

### 2.4 Runtime services

| Concept | Verdict (P) | Reason | Reference |
|---|---|---|---|
| Domain and record lifecycle events in the transaction | Accept (P1; PRD lists EVT-01/02 as P2, but audit, notification and webhooks build on them) | Decouples features: notifications and webhooks subscribe, nobody imports upward | ABP local event bus with entity events |
| Transactional outbox | Accept (P1) | INT-09: effects after commit, retries, dead letter, replay | ABP outbox |
| Inbox (deduplicated inbound messages) | Accept (P1) | INT-08: unique (source, message id) under a DB constraint | ABP inbox |
| Distributed event bus | Reject (P3) | One process plus workers; a broker only on proven need (EVT-08) | — |
| Jobs: durable queue plus schedules | Accept (P1) | JOB-01..09: lease, backoff, terminal failure, dedupe key, single flight | ABP background jobs/workers |
| Notifications: types, rules, deliveries, in-app | Accept (P1 email, plus work items via L5; P2 in-app center) | NTF-01..07: a recorded decision per recipient | BPZ notification system; ODOO |
| Real-time push (SSE/WebSocket) | Defer (P3) | Polling with query invalidation first (NTF-07) | — |
| Files: one store, attachment links, quarantine | Accept (P1) | FIL-01..07: bytes once (sha256), names per link | ABP blob storing; ODOO attachments |
| Import and export (dry run, row errors, jobs for big sizes) | Accept (P1) | REP-01..03: driven by FieldDefs | FRAPPE Data Import; ODOO import |
| Reports: catalogue, runner, print formats | Accept (P1 runner and print; P2 catalogue and schedule) | REP-05/06; access re-evaluated at run time | FRAPPE Report + Print Format; ODOO QWeb |
| Global search | Accept (P2) | REP-08: permission-filtered via the same scope as lists | SF global search |
| Integration: connection, secret reference, checkpoint, webhooks | Accept (P1) | INT-01..13: one registry, secrets never returned | BPZ webhooks; ABP |

### 2.5 Access

| Concept | Verdict (P) | Reason | Reference |
|---|---|---|---|
| Function permission (code-defined keys, role grants) | Accept (P0) | AUT-01..08 deny by default; idempotent sync of definitions | ABP permission system; ODOO access rights |
| Data scope (structured grant and restriction rules on access fields) | Accept (P1) | AUT-09, ORG-04: one compiled condition for list, get, write, export, children | SF sharing + restriction rules; ODOO record rules; D365 access depth |
| Free-form SQL or code rules stored in the database | Reject | Leaks, slow queries, unexplainable results | (FRAPPE and ODOO warn about drift and mutual cancellation) |
| Record grant (share one record) | Accept (P2) | AUT-09; cannot exceed the sharer's rights; expiry | ABP resource-based authorization; SF manual share |
| Field policy (masking, reveal, per-field write) | Accept (P0 masking and reveal, pending owner decision §8 row 61; P2 write rules) | PRV-01/02, AUD-06 | SF field-level security |
| Delegation (time-limited acting-for) | Accept (P1 for approvals; P2 for permissions) | AUT-13: both actors recorded; no re-delegation | D365 delegate; approval systems generally |
| Segregation of duties | Accept (P1) as a Check on edges | AUT-11, WFL-05: e.g. initiator ≠ approver | SF approval rules; D365 |
| Impersonation | Defer (P3) | AUT-15: banner, reason, time limit, only if justified | BPZ impersonation |
| Multi-tenancy | Reject | PRD §3 and SAAS-* | ABP multi-tenancy |

### 2.6 Organization, configuration, language and UI

| Concept | Verdict (P) | Reason | Reference |
|---|---|---|---|
| Org units (tree) and memberships | Accept (P1) | ORG-01..05; they are business data, not tenants | BPZ Organization Units; D365 business units |
| Manager hierarchy ("people under me") | Defer (P2) | Needs a reliable supervisor source; depth-limited when built | D365 hierarchy security; SF role hierarchy |
| Settings: definitions in code, values in the DB | Accept (P0) | CFG-02..06: effective value, overridden flag, restart flag | ABP settings; FRAPPE Single |
| User preferences | Accept (P1) | CFG-07: locale, zone, theme, table layout | ABP user-level settings |
| Feature flags (independent of permissions) | Accept (P0 config-driven `FeatureDef` + `Features`, pending owner decision §8 row 64; P2 stored switches, their admin UI and the module switch) | CFG-09/10: off means "unavailable", not "forbidden" | ABP features (without editions) |
| i18n: stable message keys | Accept (P0) | LOC-01: no concatenated strings; server errors carry codes | ABP localization |
| i18n: translations, language switching | Accept (P1) | LOC-03/04/05 | ABP; ODOO |
| Language administration, RTL | Defer (P2/P3) | LOC-06, LOC-09 | ABP language management |
| Metadata-driven UI shell (list, form, record page built from `/meta`) | Accept (P0) | One client half per record type; field renderers per kind | FRAPPE Desk; ODOO views; D365 model-driven apps |
| Slots for module contributions (nav, toolbar, tabs) | Accept (P1) | Contributions are pure data with id, rank and permission | ABP UI contributors |
| Low-code page designer, user CSS/HTML | Reject | UIX-14, EXT-08: no arbitrary markup | — |

### 2.7 Rejected infrastructure patterns

Generic persistence repository or UoW per repository (PRD §3, DAT-15; services use the session, `ListQuery` reads only) · DI container, custom ORM, dynamic plugin loading (PRD §3, FND-12) · EAV tables for custom fields (`Extensible`, if built, uses declared JSONB fields).

## 3. Layers

```
              ┌──────────────────────────────── frontend (TypeScript) ───────────────────────────────┐
 L9  UI       │ 9.5 shell · 9.4 pages · 9.3 record runtime · 9.2b session/i18n · 9.2a api · 9.1 tokens+primitives │
              └─────────────────────────── contract: OpenAPI + /app-config + /meta ──────────────────────┘
 L8  HTTP      8.3 bootstrap (install, CLI) · 8.2 <pkg>/api.py admin+feature routers · 8.1 http core (errors, deps, record_router)
 L7  Services  7.5 collaboration · 7.4 exchange (import/export), reports · 7.3 notify · 7.2 integration · 7.1 templates (incl. print rendering), files, search
 L6  App       6.3 actions (Action, runner, ActionCatalog, from_machine) · 6.2 services (Query/Command, idempotency) · 6.1 query (ListQuery, QuerySpec, Page)
 L5  Behaviour 5.3 documents (lock/totals/post/reverse/revise/flow), approval · 5.2 numbering, work · 5.1 workflow (state machine, SoD, EdgePolicy/TransitionHook/StateLock protocols)
 L4  Access    4.2 access (permissions, scope, grants, field policy, delegation, actor resolver) · 4.1 identity (users, sessions, keys), org
 L3  Runtime   3.4 retention · 3.3 outbox, inbox, jobs · 3.2 auditing, history · 3.1 i18n, settings, events, observability
 L2  Data      2.1 data (Entity, keys, column mixins, UnitOfWork (append-only items, round loop, statement filters, integrity reads), Check, criteria compiler, PlaceholderDef, time/SQL guards)
 L1  Metadata  1.1 records (Module, RecordType, RecordKind, Capability, FieldDef, RecordRef, Criteria, protocols: SessionHook, RouteSpec, CatalogView, SeedContributor, NavItem, ActorResolver, RetentionTarget, StatementFilter, OwnerUnitResolver; data: AuditEntry, JobRequest)
 L0  Kernel    0.1 kernel (ExecutionContext, Actor, Clock, Locale, errors, Severity/Finding, Money, Quantity, Currency, UnitConverter, to_instant, Registry, SecretRef, PlatformConfig, Background)
```

**Import rule.** Each package has a rank such as `4.2`; code may import only packages of a **strictly lower** rank. Packages sharing a rank are siblings and never import each other (if one needs the other, one moves). Inside a package anything goes, without cycles. A package's `api.py` submodule ranks at **8.2** whatever its package's rank, so a feature's HTTP code sits next to it without pulling routers down. Lower layers reach higher ones only by **inversion**: events (a notifier subscribes to record events), protocols declared low and implemented high (`GrantContributor` in access, implemented by work items; v5: `EdgePolicy`, `TransitionHook` and `StateLock` in workflow 5.1, implemented by numbering, work, documents and approval), and callables registered at `install()` (`JobDef.handler`). v6 (B3): L6 has three ranks, 6.1 `query` · 6.2 `services` (with `idempotency` inside it) · 6.3 `actions`, so the action runner imports `Idempotency`, `Ack` and `CommandService` downward; `QueryService.meta()` carries no actions, and the L8 `/meta` route merges `ActionCatalog.meta()` from 6.3. v7 (I1): L7 has five ranks, 7.1 `templates`, `files`, `search` · 7.2 `integration` · 7.3 `notify` · 7.4 `exchange`, `reports` · 7.5 `collaboration`, so notify reaches templates, files and integration downward, and exchange and reports reach notify. v9 (I12): L9 ranks 9.2a `api` · 9.2b `session`, `i18n`, because `session` and `i18n` call `api`; sub-ranks compare by number, then letter (9.2a < 9.2b < 9.3).

**Why metadata is L1.** The data filter (L4), the UoW hooks (L2) and the history hook (L3) all need `RecordType` and `FieldDef`, so metadata sits below data. It is pure data: it imports only the kernel, SQLAlchemy inspection and Pydantic. Every type a lower layer must name but a higher layer implements is declared here as a protocol or data class (`SessionHook`, `RouteSpec`, `CatalogView`, `SeedContributor`, `NavItem`, `ActorResolver`, `RetentionTarget`, `StatementFilter`, `OwnerUnitResolver`), and so is every record a lower or sibling package hands to a higher one through `uow.items` (`AuditEntry`, `JobRequest`), so no signature points upward.

**Guard test** (`tests/architecture/test_layers.py`, in CI, TST-07). It reads one table, `LAYERS` in `platform/_layers.py` (package path → rank, plus the `*/api.py` rule), walks every `platform/**/*.py` with `ast`, and collects every `import`/`from … import`, including those inside functions and `TYPE_CHECKING` blocks (no exemption). It fails when: an imported platform rank is ≥ the importer's rank (siblings included); a platform file is unmapped (every new package must be ranked); a name is imported from inside another package instead of its `__init__` (public-API rule; v8 (M1) exemption: `bootstrap` (8.3) imports each package's `api` submodule directly, because an `__init__` cannot export 8.2 code without pulling it down; no other deep import is exempt); a platform file imports a module; or packages form a cycle. The message names the edge and both ranks. The frontend gets the same table as `layers.json`, fed to `eslint-plugin-boundaries` (or dependency-cruiser) in the same CI step. Modules rank above the platform, may import any platform public API, and never another module's internals (FND-06).

## 4. Class model

Each subsection gives signatures, then a table. Each table row gives the class's responsibility, its invariants, its dependencies, its PRD requirement IDs and its priority (P).

### 4.0 L0 Kernel (`kernel`)

```python
class ActorKind(StrEnum): USER = "user"; SERVICE = "service"; SYSTEM = "system"
    ANONYMOUS = "anonymous"   # v8 (I6, L0 touch): public routes only; no id, no roles, no keys, scope none (§4.8)
class Origin(StrEnum): REQUEST = "request"; JOB = "job"; OUTBOX = "outbox"; CLI = "cli"; TEST = "test"   # the one execution-origin vocabulary
@dataclass(frozen=True)
class Actor:  id: str | None; name: str; kind: ActorKind; roles: frozenset[str]; on_behalf_of: "Actor | None" = None
@dataclass(frozen=True)
class Locale:  language: str; zone: str; date_style: str = "iso"     # zone: validated IANA key, no default
class Clock(Protocol):  zone: ZoneInfo; def now(self) -> datetime; def today(self) -> date
    # now() is aware UTC; zone = business zone; today() = now() in the business zone; a UoW reads now() once
@dataclass(frozen=True)
class ExecutionContext:
    actor: Actor; correlation_id: str; causation_id: str | None; clock: Clock; locale: Locale; origin: Origin
    @classmethod
    def current(cls) -> "ExecutionContext"   # contextvar, reset in finally; holds no UoW
    def derive(self, *, actor: Actor | None = None, origin: Origin | None = None,
               causation_id: str | None = None) -> "ExecutionContext"
Primitive = str | int | bool | None                 # Decimal and dates travel as str
class PlatformError(Exception): code: str; params: Mapping[str, Primitive]; status: int   # params keys allowlisted per code
# BusinessError 422 · NotFound 404 · PermissionDenied 403 · Conflict 409 (stale version, key reuse)
# NeedsDecision 409 (carries findings: tuple[Finding, ...])
class Severity(StrEnum): BLOCK = "block"; REASON = "reason_required"; CONFIRM = "confirm"; WARN = "warn"
@dataclass(frozen=True)
class Finding: code: str; severity: Severity; params: Mapping[str, Primitive]; field: str | None = None
    def digest(self) -> str                         # sha256 over code + canonical params; an Ack names bind_digest(finding, target) built from it (v6, §4.2)
@dataclass(frozen=True) class Currency: code: str; minor_units: int          # registry entry (ISO 4217 seed)
@dataclass(frozen=True) class Money:    amount: Decimal; currency: str       # + − refuse mixed currencies
@dataclass(frozen=True) class Quantity: value: Decimal; unit: str            # + − refuse mixed units
ROUNDING = ROUND_HALF_UP                             # the one rounding mode
def quantize(value: Decimal, point: str, *, currency: Currency | None = None) -> Decimal   # only at declared points
class UnitConverter(Protocol): def convert(self, q: Quantity, to: str, *, context: tuple[str, str] | None = None) -> Quantity
    # v10 (C21): context = (record type, id); L0 names no L1 type
def to_instant(local: datetime, zone: str, *, on_gap: Literal["raise", "shift_forward"] = "raise",
               on_fold: Literal["earlier", "later"] = "earlier") -> datetime   # the only local → UTC conversion
def start_of_day(d: date, zone: str) -> datetime     # aware UTC instant of local midnight
class Registry(Generic[K, V]):  def add(self, key: K, value: V); def __getitem__(self, key: K) -> V; def freeze(self)
@dataclass(frozen=True)
class SecretRef: name: str                       # v10 (C11, P6): moved here from integration (7.2), which re-exports it;
                                                # resolved from env or a secret store; used by PlatformConfig.database in the MVP
@dataclass(frozen=True)
class PlatformConfig:                            # built once from pydantic-settings, passed to install()
    app_name; environment: "dev" | "test" | "prod"   # v8 (I11, L0 touch): required, no default (config.environment_missing)
    base_url; allowed_origins; database: SecretRef; identity
    trusted_proxies: tuple[IPv4Network | IPv6Network, ...] = ()   # v8 (I8, L0 touch): peers whose X-Forwarded-* headers are read (§4.8)
    http: HttpConfig = HttpConfig()   # v8 (I7, L0 touch): max_json_bytes 1 MiB, max_upload_bytes 50 MiB, request_timeout 30 s,
                                      # statement_timeout 15 s, idle_in_transaction_timeout 30 s, lock_timeout 5 s, metrics_bind: str | None = None
    business_zone: str                           # required, no default; validated with ZoneInfo
    default_locale = "en"; list_max_page = 200; auditing; storage | None; mail | None; jobs | None; feature_ceiling: frozenset[str]
    # every secret is SecretStr or SecretRef; repr()/str() and the install report show "***"
def spawn(coro, *, name: str, ctx: ExecutionContext) -> asyncio.Task   # runs in a fresh contextvars.Context() with ctx set
```

| Class | Responsibility | Invariants | Deps | PRD | P |
|---|---|---|---|---|---|
| `Actor`, `ActorKind` | Who acts | SYSTEM and SERVICE are never shown as users; `on_behalf_of` only via Delegation; `roles` is a request-time snapshot, never trusted for delayed work; v8 (L0 touch): ANONYMOUS acts only on public routes, holds no keys and has scope `none` | – | FND-07, AUD-04, AUT-10 | P0 |
| `ExecutionContext`, `Origin` | One ambient context per request, job or outbox run | Never leaks across requests; jobs carry an explicit derived context; `origin` uses the one `Origin` enum (also in `AuditLog`); the inbound correlation id is accepted only if ≤ 64 chars of `[A-Za-z0-9._-]`, otherwise replaced | Actor, Clock, Locale | FND-07, JOB-10, OPS-07 | P0 |
| `Clock`, `Locale`, `to_instant`, `start_of_day` | One "now", one business day, a display locale | Stored instants are UTC; `business_zone` and `Locale.zone` are required IANA keys; `to_instant` uses `zoneinfo` fold and a round-trip check | – | DAT-09, LOC-02 | P0 |
| Error family | Expected refusals with stable, translatable codes | `code` never changes once released; `params` are allowlisted primitives; never input values, driver text or secrets | – | API-03/04/11, LOC-01, SEC-05 | P0 |
| `Severity`, `Finding` | Outcome of a domain check (pure data, so errors and HTTP can carry it) | BLOCK is never overridable; `digest()` binds an acknowledgement to code and params | – | API-03 | P0 |
| `Money`, `Quantity`, `Currency`, `quantize`, `UnitConverter` | Exact values | Decimal only; currency or unit always present; no arithmetic across currencies or units; `HALF_UP` only at named points; conversion only through a module-supplied `UnitConverter` | – | DAT-09 | P0 |
| `Registry` | Keyed catalogue | Refuses duplicates; frozen after install; owned by a `Catalog` instance, never a module global | – | FND-01 | P0 |
| `PlatformConfig`, `SecretRef` | All infrastructure configuration in one object; a named reference to a secret (v10, C11) | Validated at startup; secrets are `SecretStr`/`SecretRef` with a masked repr; v8 (L0 touch): `environment` required with no default; `trusted_proxies` and `http` limits read by L8 | – | FND-08, CFG-01/05, SEC-06 | P0 |
| `spawn` (Background) | Supervised background tasks | No bare `create_task`; the task runs in a fresh `contextvars.Context()` with an explicitly derived `ctx`; it never inherits the caller's UoW or session; drained on shutdown | – | FND-10, DAT-02 | P0 |

### 4.1 L1 Metadata (`records`)

```python
class RecordKind(StrEnum): MASTER; CONFIG; DOCUMENT; ENTRY; LOG; PART; READ_MODEL
@dataclass(frozen=True)
class RecordRef:  type: str; id: str                # id is text on the wire; RecordType.id_type parses it
@dataclass(frozen=True)
class RecordType:
    key: str; model: type; label: str; kind: RecordKind     # key = "<module>.<name>", never renamed
    read: str; write: str | None = None; delete: str | None = None   # permission keys; None = no generic route
    key_field: str = "id"; id_type: Literal["int", "str", "uuid"] = "int"
    parent: str | None = None; parent_key: str | None = None    # PART (and ENTRY with a parent)
    title_field: str | None = None; number_field: str | None = None; retention: str | None = None
    status_fields: tuple[str, ...] = ()             # bound machines; first is primary
    fields: Mapping[str, "FieldDef"]; capabilities: Mapping[str, Any]   # capability name → configured value
class Record:                                        # root marker; class kwargs → cls.__record_spec__ (no global list)
    def __init_subclass__(cls, *, kind: RecordKind, read: str, record_type: str | None = None, label: str | None = None,
                          write: str | None = None, delete: str | None = None, key_field: str = "id",
                          id_type: Literal["int", "str", "uuid"] = "int", parent: str | None = None, parent_key: str | None = None,
                          title_field: str | None = None, number_field: str | None = None, retention: str | None = None,
                          **capability_kwargs: Mapping[str, Any]) -> None: ...
    # v10 (C9, P16): every RecordType attribute has its kwarg, and `read` is always required. A platform record (under platform/)
    # may omit record_type and label: they derive from the class as "platform.<snake_name>" and the message key
    # "platform.<snake_name>.label"; a module record gives both (record.kind_rule).
    # v10 (C9, S1): the one capability kwarg shape is nested: one keyword per capability, named by Capability.capability, whose
    # value is a dict of that capability's `kwargs`: scoped={"access": {...}}, stateful={"machines": (...)},
    # sequenced={"series": "...", "field": "number"}, lockable={...}, append_only={"mutable": (...)}; no flat capability kwargs.
    # A Sequenced record's number_field defaults to sequenced["field"].
class Capability:                                   # protocol for behaviour mixins
    capability: ClassVar[str]; kwargs: ClassVar[tuple[str, ...]]
    requires: ClassVar[tuple[str, ...]] = ()        # e.g. lockable requires stateful
    kinds: ClassVar[frozenset[RecordKind] | None] = None
    @classmethod
    def configure(cls, model: type, **kw) -> Any                            # after mapping
    @classmethod
    def validate(cls, rt: RecordType, catalog: "CatalogView") -> list[str]  # install-time problems
    @classmethod
    def session_hooks(cls, rt) -> Sequence["SessionHook"]                   # attached to the UoW
    @classmethod
    def routes(cls, rt) -> Sequence["RouteSpec"]                            # sub-resources mounted at L8
    @classmethod
    def meta(cls, rt, ctx) -> Mapping[str, Any]                             # what /meta says about it
class Definition(Protocol):                         # anything a module contributes besides records
    definition_kind: ClassVar[str]                  # "permission", "setting", "series", "gate", "placeholder", ...
    key: str
    def validate(self, catalog: "CatalogView") -> list[str]   # v8 (B2, L1 touch): install-time problems, each "<refusal code>: <where>"; [] when none
class CatalogView(Protocol):                        # read-only; implemented by Catalog (L8)
    def record_type(self, key: str) -> RecordType; def definitions(self, kind: str) -> Mapping[str, Definition]
class UowView(Protocol):                             # what a hook sees
    session: Any; ctx: ExecutionContext; now: datetime
    items: Mapping[str, list[Any]]                   # append-only lists only; a non-list value raises
    def unread(self, key: str, hook: "SessionHook") -> list[Any]   # entries appended since this hook last read the list
class SessionHook(Protocol):                         # declared here, run by data (L2), implemented at any rank
    name: str; rank: int; consumes: tuple[str, ...] = ()   # items lists this hook reads
    # 10–40 sync before_flush · 50 sync after_flush accumulators · 60–70 async before_commit · 90 after_commit hints
    def before_flush(self, uow: UowView) -> None; def after_flush(self, uow: UowView) -> None
    async def before_commit(self, uow: UowView) -> None
    def after_commit(self, uow: UowView) -> None; def after_rollback(self, uow: UowView) -> None   # never business writes
@dataclass(frozen=True)
class RouteSpec: method: str; path: str; handler: Callable[..., Awaitable[Any]]; permission: str; op: str   # L8 mounts it
@dataclass(frozen=True)
class NavItem: id: str; label_key: str; path: str; rank: int; permission: str | None = None; feature: str | None = None
    # v10 (C22): None = any signed-in actor; "public" removed, as for the L9 Contribution (v9 M6)
class SeedContributor(Protocol): key: str; async def seed(self, uow: UowView) -> None              # idempotent
@dataclass(frozen=True)
class AuditEntry: action: str; ref: RecordRef | None; result: Literal["success", "failed", "denied"]
                  safe: Mapping[str, Primitive]; security_kind: str | None = None    # appended to items["audit"]
@dataclass(frozen=True)
class JobRequest: key: str; payload: Mapping[str, Any]; dedupe_key: str | None = None; run_at: datetime | None = None
class ActorResolver(Protocol):                       # implemented by access (4.2), which reads identity and permissions (v4, I7)
    async def resolve(self, snapshot: Mapping[str, Primitive], *, require: str | None = None) -> Actor
    # raises job.actor_inactive or job.not_permitted: terminal, never retried
class RetentionTarget(Protocol):                     # registered by history, auditing, inbox, outbox, files
    key: str; async def purge(self, uow: UowView, *, cutoff: datetime, held: "Select") -> int
class StatementFilter(Protocol):                     # v4: declared here, run by the UoW (L2) on every execute, implemented by access (L4)
    name: str
    def apply(self, stmt: Any, uow: UowView, options: Mapping[str, Any]) -> Any   # narrowed statement, or raise (fail closed)
    # must skip a statement whose options carry `platform_integrity` (L2 integrity reads)
class OwnerUnitResolver(Protocol):                   # v4: used by Owned (L2), implemented by org (L4)
    async def owner_unit(self, uow: UowView, owner_id: str) -> str | None   # current primary unit id; None → create refused
@dataclass(frozen=True)
class Module:
    name: str; version: str; depends_on: tuple[str, ...] = (); records: tuple[type, ...] = ()
    definitions: tuple[Definition, ...] = ()   # permissions, settings, features, series, gates, flows, jobs, placeholders, ...
    seeds: tuple[SeedContributor, ...] = (); routers: tuple[object, ...] = (); nav: tuple[NavItem, ...] = ()
    # routers: APIRouter instances, opaque below L8 (L8 checks the type)
    services: tuple[type, ...] = ()   # v10 (P1): QueryService/CommandService classes, opaque here; install pairs each with
                                      # its record type through the class's `record` for the record router (§4.8 step 8)
@dataclass(frozen=True)                             # pure data; compiled at L2, evaluated at L4/L5
class Condition: field: str; op: Literal["=", "!=", "in", "not_in", "<", "<=", ">", ">=", "between",
                                         "empty", "child_of"]; value: Any   # literal or a placeholder key, e.g. "{me}"
@dataclass(frozen=True)
class Criteria: all_of: tuple[Condition, ...] = (); any_of: tuple["Criteria", ...] = ()
```

**Kind rules.** These are checked by `install()`, which refuses on any violation. There is no legacy code, so there is no warn mode.

| Kind | Must have | Must not have | Default behaviours |
|---|---|---|---|
| MASTER | `Audited`, `Deactivatable`, `title_field` | hard delete, unless `delete=` is declared and no reference exists | list, form, picker, import/export, history |
| CONFIG | `Audited`, `Deactivatable`, a write permission in the module's config group | `Owned`, `Stateful` | config page, import/export, history |
| DOCUMENT | `Audited`, `Versioned`, `number_field` (from `Sequenced` or `Sourced`), at least one status field | hard delete after the first non-initial state | record page, number, status stepper, edge actions, tabs |
| ENTRY | `AppendOnly`, `write=None` (only services post), a source reference | `Versioned`, updates, delete | read-only list, export, drill to source |
| LOG | `AppendOnly`, `retention` (built-in `keep_forever` when none is declared) | `Versioned`, history of itself | admin read-only list, retention job |
| PART | `parent`, `parent_key`, `PartOf`, a `Versioned` root | its own access rules, its own number | edited inside the parent; a write bumps the root version |
| READ_MODEL | a selectable (view or select) | any write | list and export only |

**FieldDef.**

```python
class FieldKind(StrEnum): TEXT; LONGTEXT; INT; DECIMAL; MONEY; QTY; PERCENT; DATE; INSTANT; LOCAL_DATETIME; TIME; BOOL; ENUM; REF; TREE; JSON; FILE; EMAIL; PHONE; URL
class Sensitivity(StrEnum): NORMAL; PERSONAL; CONFIDENTIAL; SECRET
@dataclass(frozen=True)
class ListUse:  sort = True; filter = True; search = False; group = False; total = False; visible = True
@dataclass(frozen=True)
class FormUse:  on = {"create", "update"}; required = False; section: str | None; widget: str | None; editable_when: Criteria | None
@dataclass(frozen=True)
class FieldDef:
    name: str; kind: FieldKind; label_key: str | None = None; help_key: str | None = None
    expr: Any = None                     # SQL expression; default = mapped attribute
    ref: str | None = None               # REF/TREE target record type
    enum: type[Enum] | None = None; currency_field: str | None = None; unit_field: str | None = None
    # v10 (S2): on a PART, currency_field may be "root.<field>", the root's currency column (Totals.part_currency checks it)
    zone_field: str | None = None        # TIME and LOCAL_DATETIME: column holding the IANA zone
    precision: tuple[int, int] | None = None   # NUMERIC(p, s); default per kind (Exact values)
    list: ListUse | None = ListUse(); form: FormUse | None = None
    export: bool = True; importable: bool = False
    access: bool = False                 # usable in access conditions; must be indexed
    sensitivity: Sensitivity = Sensitivity.NORMAL
    reveal: str | None = None            # v10 (C13): the reveal permission key; required when sensitivity ≥ PERSONAL
    history: bool = True                 # in the entity change history allowlist
    snapshot_of: tuple[str, str] | None = None   # copied from a referenced master at write time
def fields_of(model: type, *, overrides: Mapping[str, FieldDef] = {}, exclude: Iterable[str] = ()) -> dict[str, FieldDef]:
    """Infers kind, enum, required and length from mapped columns and constraints; overrides win."""
# v10 (P1): a record's FieldDefs are cls.__fields__ when set, else fields_of(cls). fields_of needs the mapped class, so
# __fields__ is assigned after the class body: Contact.__fields__ = fields_of(Contact, overrides={...}); install reads it.
```

| Class | Responsibility | Invariants | Deps | PRD | P |
|---|---|---|---|---|---|
| `Module` | Explicit manifest of what a module contributes | `depends_on` is acyclic; every key starts with `name.` | Definition | FND-01/06, FND-12 | P0 |
| `RecordType`, `Record` | Name, describe and guard an entity type | Key is stable. Permission keys exist. Kind rules hold. The class kwargs are only collected; registration happens in `install()` | Registry | FND-06, DAT-04 | P0 |
| `RecordKind` | Rule set per classification | As in the kind table | – | DAT-06, DAT-12 | P0 |
| `Capability` | Protocol for behaviour mixins | v10 (S4): a column capability (`Owned`, `Hierarchical`) adds the columns it lists; every other capability declares no columns and only checks the ones it names; `requires` and `kinds` respected | RecordType | FND-05 | P0 |
| `FieldDef`, `fields_of` | One field definition for every use | `access=True` ⇒ indexed. Sensitivity ≥ PERSONAL ⇒ `FieldDef.reveal` names a `PermissionDef` (v10, C13). DTO fields ⊆ FieldDefs (guard). Never builds a writable DTO | RecordType | API-02/05, CRUD-01..03, PRV-01, AUD-06/09, REP-01/02 | P0 |
| `RecordRef` | Polymorphic pointer | Every table with a `record_type` column is a registered polymorphic child (guard) | RecordType | DAT-04, FIL-05 | P0 |
| `Criteria`, `Condition` | Structured, storable conditions; no SQL or code | Only `access` or declared fields; at most one relation hop; bounded size; every placeholder key is a registered `PlaceholderDef` (install check); v5 (I8, L0–L4 touch): a condition on a MONEY field takes a `Money` value and the field must declare `currency_field`, else install refuses | FieldDef | AUT-09, ORG-04, AUT-14 | P0 (list filters, v10 C4/P2), P1 (stored criteria) |
| `CatalogView`, `UowView`, `SessionHook`, `RouteSpec`, `NavItem`, `SeedContributor`, `ActorResolver`, `RetentionTarget`, `StatementFilter`, `OwnerUnitResolver`, `AuditEntry`, `JobRequest` | Types lower layers name and higher layers implement | Pure protocols or data; no implementation at L1 | – | FND-01/05 | P0 |
| `Definition` protocol (implemented by `PermissionDef`, `SettingDef`, `FeatureDef`, `NumberSeries`, `ApprovalGate`, `FlowRule`, `JobDef`, `NotificationType`, `ReportDef`, `AccessField`, `PlaceholderDef`, `ConstraintCode` (v10) in their own packages) | Lets a manifest at L1 carry catalogues defined higher up, with no upward import | Filled only from manifests into the `Catalog` of one `install()`; frozen after install; v8 (L1 touch): each definition's `validate(catalog)` runs at install step 3 (§4.8), as `Capability.validate` does for record types | Registry | AUT-01, CFG-02/09, JOB-02, NTF-01, REP-06 | P0–P2 |

Reviewer note on "Criteria priority is P2 (AUT-14)" — not adopted because `Criteria` also carries the P1 data scope (AUT-09, ORG-04; build step B5) and the document's convention gives a class the highest priority it serves. Admin-authored policy conditions in the AUT-14 sense stay P2; the citation now lists all three IDs.

**Time model.** Four kinds store time; nothing else does.

| Kind | Column | Python and API | UI | Use |
|---|---|---|---|---|
| `INSTANT` | `timestamptz` | aware UTC; Pydantic `AwareDatetime` (naive input → 422); `"2026-01-15T14:30:00Z"` | `Intl.DateTimeFormat` with `timeZone` = user zone, else business zone; never a fixed offset | when something happened |
| `DATE` | `date` | `date`; `"YYYY-MM-DD"`; never converted through a zone | a string or `Temporal.PlainDate`; never `new Date(str)` | calendar dates (due, valid from) |
| `TIME` | `time` + `zone_field` | `"HH:MM[:SS]"` plus the zone | shown with its zone | a recurring wall-clock time |
| `LOCAL_DATETIME` | `timestamp` (no tz) + `zone_field` | `{"local": "2026-03-29T02:30:00", "zone": "Europe/Berlin"}` | shown as entered, with its zone | a future wall-clock event; any cached instant is recomputed when tzdata changes |

- **Storage.** `Base` sets `type_annotation_map={datetime: DateTime(timezone=True)}`; `install()` fails on any naive `TIMESTAMP` column whose FieldDef is not `LOCAL_DATETIME`. Every DB connection pins `TimeZone=UTC`.
- **Zones.** `PlatformConfig.business_zone` is required (no UTC default) and validated with `ZoneInfo`; so is `Locale.zone`. Every IANA key (config, preferences, `zone_field` values, `ScheduleDef.zone`) is validated. The `tzdata` package is pinned and its version recorded, so a tzdata upgrade triggers recomputation of cached instants.
- **Business day.** `Clock.today()` is `now()` in the business zone. `{today}`, number-series dates and their year/month reset, and inclusive `Delegation` dates all use it.
- **Filtering and grouping.** A date range `d1..d2` on an `INSTANT` compiles to `[start_of_day(d1, zone), start_of_day(d2 + 1 day, zone))`, each bound converted separately (a DST day has 23 or 25 hours). Day and month grouping use `AT TIME ZONE <business_zone>`. A guard (SQL compile hook plus an `ast` test) refuses `::date`, `date()` and `date_trunc` on a `timestamptz` without a zone argument.
- **Local to instant.** Only `to_instant(local, zone, on_gap=raise|shift_forward, on_fold=earlier|later)` converts; it uses `zoneinfo` `fold` and checks the round trip. `ScheduleDef` declares its `on_gap` and `on_fold`.
- **Metadata.** `/meta` exposes each field's kind and `zone_field`; the client picks renderers from them.
- **Why this is enough.** An instant shown in its IANA zone shows a winter record at its winter local time even in summer, because the formatter applies the offset in force at that instant. Display breaks only with a fixed offset, a naive column, or the current offset applied to every value; all three are refused above.

**Exact values.**

- `DECIMAL`, `MONEY`, `QTY` and `PERCENT` map to `NUMERIC(p, s)`: defaults MONEY (19,4), QTY (19,6), PERCENT (9,4), DECIMAL declared; `FieldDef.precision` overrides. A float column for them fails install.
- `PERCENT` is 0–100, chosen because it is what users type, see, import and export, so no boundary multiplies by 100; the one division sits in `pct_of()`.
- `Currency` is a registry with minor units. `quantize()` rounds `HALF_UP` only at points a module declares (such as "line" and "total"), to the currency's minor units for MONEY.
- `Money` and `Quantity` refuse arithmetic across currencies or units. Unit conversion is a `UnitConverter` protocol a module supplies; the core does no conversion.
- Decimals travel as JSON strings (`"12.50"`); the UI never calls `parseFloat` and formats the string.

### 4.2 L2 Data (`data`)

```python
NAMING = {"ix": "ix_%(column_0_label)s", "uq": "uq_%(table_name)s_%(column_0_name)s", "ck": "ck_%(table_name)s_%(constraint_name)s",
          "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s", "pk": "pk_%(table_name)s"}
def make_base() -> type[DeclarativeBase]   # MetaData(naming_convention=NAMING), type_annotation_map={datetime: DateTime(timezone=True)}
                                           # one per application; tests make their own
class Entity:  created_at: Mapped[datetime]          # timestamptz; no primary key (key-agnostic)
class IntKey:  id: Mapped[int]       = mapped_column(BigInteger, primary_key=True)
class UuidKey: id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid7)
class PartitionedKey(Entity): id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)   # + created_at as a key column
    # v10 (P4): the month-partitioned evidence tables; PostgreSQL requires the partition key in every unique constraint, so the
    # primary key is (id, created_at); id stays unique through its identity, and by-id reads use id alone
# natural key: the model declares its own primary key and RecordType(key_field="code", id_type="str")
class CreationAudited(Entity): created_by: Mapped[str | None]; created_by_name: Mapped[str]
class Audited(CreationAudited): updated_at: Mapped[datetime | None]; updated_by: ...; updated_by_name: ...
class Versioned:     version: Mapped[int]       # explicit compare with the client version, then version_id_col for the race
    def check_version(self, client_version: int) -> None   # Conflict 409 before any mutation
class Deactivatable: active: Mapped[bool]; deactivated_at; deactivated_by
class SoftDeletable: deleted_at; deleted_by                     # dormant; unique indexes partial on deleted_at IS NULL
class PartOf:  def __init__(self, root: type, fk: str)   # class attr: __part_of__ = PartOf(Root, "root_id"); root is Versioned
class AppendOnly(Capability):   capability = "append_only"; kwargs = ("mutable",)   # narrow allowlist
class Sourced(Capability):      capability = "sourced"; kwargs = ("system_field", "external_id_field", "provenance_field")
    @classmethod
    async def upsert(cls, uow, *, system: str, external_id: str, values: Mapping[str, Any]) -> tuple[Any, bool]: ...
class Owned(Capability):        capability = "owned"; kwargs = ("owner_rule",)
    # columns: owner_id, owner_name, owner_unit_id; owner unit stamped at create via OwnerUnitResolver (v4: no copied path, B3)
class Hierarchical(Capability): capability = "tree"; kwargs = ("label_field",)
    # columns: parent_id, path (ids, e.g. "12.57"; COLLATE "C"), depth, rank; move = one UoW with cycle guard
    # descendants of p: path >= p || '.' AND path < p || '/' (v4, I11)
class Classified(Capability):   capability = "classified"; kwargs = ("tree", "field")   # files a record under a tree node
class Scoped(Capability):       capability = "scoped"; kwargs = ("access",)   # {"unit": "owner_unit_id", "region": "region_id"}; TREE fields map node ids
class Taggable(Capability): ...    # P2
class Extensible(Capability): ...  # P2: extra JSONB, declared ExtraFieldDefs only
class UnitOfWork(UowView):         # sessionmaker(expire_on_commit=False); relationships default lazy="raise"
    session: AsyncSession; ctx: ExecutionContext; now: datetime; items: dict[str, list[Any]]   # now = ctx.clock.now(), read once
    async def __aenter__(self) -> "UnitOfWork"; async def __aexit__(self, *exc) -> None   # owner only; nested → join or raise
    async def commit(self) -> None; async def rollback(self) -> None                       # owner only
    def savepoint(self) -> AsyncContextManager[None]   # marks every items list and read cursor; rollback truncates both
    def integrity(self, reason: str) -> "IntegrityReads"   # v4 (I4): unfiltered checks that never return rows
class IntegrityReads:   # statements carry execution_options(platform_integrity=reason); every StatementFilter skips them
    async def exists(self, stmt) -> bool; async def count(self, stmt) -> int; async def execute(self, dml) -> int   # no row results
class UnitOfWorkFactory:  def __init__(self, sessionmaker, hooks: Sequence[SessionHook], *, statement_filters: Sequence[StatementFilter] = (),
                                       max_rounds: int = 10, max_events: int = 10_000)   # filters attached to do_orm_execute (v4)
                          def __call__(self, ctx, *, join: Literal["require_new", "join"] = "require_new") -> UnitOfWork
class Check(Protocol):  code: str; async def __call__(self, uow, entity, change: Mapping[str, Any]) -> Finding | None
@dataclass(frozen=True)
class PlaceholderDef(Definition): key: str; kind: FieldKind; resolve: Callable[[UowView], Awaitable[Any]]
    # registered by higher packages: "{me}", "{my_units}", "{my_unit_tree}" by access (L4); "{today}" (business zone) here
class ConstraintCodes:  def code_for(self, constraint_name: str) -> str   # unique/fk/check name → stable error code
@dataclass(frozen=True)
class ConstraintCode(Definition): key: str; constraint: str   # v10 (S5): key = the stable error code ("crm.contact_type.code_taken"),
    # constraint = its NAMING name ("uq_crm_contact_type_code"); ConstraintCodes is built from these at install
def compile_criteria(c: Criteria, model: type, uow: UowView, placeholders: CatalogView) -> ColumnElement[bool]
    # v4 (I12): two-valued output; every operator except `empty` is FALSE on NULL (`col IS NOT NULL AND …`); `admits()` agrees
    # v5 (I8): a Money value on a MONEY field compiles to `<currency_field> = :currency AND <amount> <op> :amount`
def admits(c: Criteria, row: Any, uow: UowView, placeholders: CatalogView) -> bool   # unflushed rows only
@dataclass(frozen=True)
class Ack: digests: frozenset[str]; reason: str | None = None   # v5 (M2): moved here from services (L6) so workflow (L5) can take it; re-exported by services
def bind_digest(f: Finding, *, target: str) -> str   # v6 (I4, L0–L5 touch): sha256(f.digest() + target); target = "<type>:<id>@<version>" or "req:<request hash>"; Ack.digests hold these
```

**Items and rounds.** The UoW knows no feature and no item type. `items` holds named, append-only lists (`events`, `audit`, `history`, `outbox`, `jobs`, acknowledgements, …); a non-list value is refused. Each hook declares the lists it `consumes`, and the UoW keeps one read cursor per (hook, list). A hook has pending work when `unread()` is non-empty for any list it consumes.

**Commit algorithm** (covered by a test). Ranks 10–40 are synchronous `before_flush` hooks: 10 provenance fill (`Audited`, `Owned`) → 20 refusals: append-only rows, locked documents and their PART children (v5, B3), direct status writes → 25 header totals recomputed from PART lines (`Totals`, v5, I9) → 30 root version bump (`PartOf`) → 40 history capture into `items["history"]`. Rank 50 hooks are synchronous `after_flush` accumulators: record events into `items["events"]` (more than `max_events` → `uow.too_many_events`). Ranks 60–70 are asynchronous `before_commit` steps: 60 in-transaction handlers (invariants only), 64 history writer, 65 audit writer, 70 outbox relay and job enqueue. `commit()`:

1. `flush()`.
2. Round loop: run every `before_commit` hook that has pending work, in rank sequence, then `flush()` (which may append new entries). Stop when a full round finds no pending work; more than `max_rounds` → `uow.event_loop` and rollback.
3. Final `flush()`; assert that no consumed list has unread entries, else `uow.event_loop`.
4. `COMMIT`. Durable wake-ups were sent inside the transaction with `pg_notify` (delivered only on commit); workers also poll.
5. `after_commit` (rank 90): in-process hints only. The owner then flushes the `AuditSink` (§4.3), also after a rollback.

After any flush exception the UoW is poisoned: every further call raises, and only rollback and exit are allowed. Only the owner (router dependency, job runner, CLI command) opens and commits; a nested `UnitOfWorkFactory` call with `join="join"` returns the outer UoW, and the default `require_new` raises inside an open UoW. `savepoint()` records the length of every items list and every read cursor and truncates both when the savepoint rolls back, so a rolled-back nested step leaves no events, audit entries, outbox or job requests behind.

| Class | Responsibility | Invariants | Deps | PRD | P |
|---|---|---|---|---|---|
| `Entity`, `IntKey`, `UuidKey`, `PartitionedKey` (v10, P4), `make_base` | Provenance without a key; the key is chosen per entity | No base declares a primary key; tests cover int, str and uuid record types; `NAMING` gives every constraint a stable name; test models use their own `MetaData` | – | DAT-04/05/06 | P0 |
| `Audited` family | Who and when | `*_by_name` kept for SYSTEM/SERVICE actors; timestamps are `uow.now` (one instant per UoW) | ExecutionContext | DAT-05, DAT-09 | P0 |
| `Versioned` | Stale-write refusal | The client-sent version is compared explicitly before the mutation; `version_id_col` still guards the race between read and write; a PART edit carries the root's client version | – | DAT-11, CRUD-10 | P0 |
| `Deactivatable` | Retire without delete | Inactive rows remain readable by reference; pickers hide them | – | DAT-12 | P0 |
| `SoftDeletable` | Archive and restore | Hidden by the data filter; bypass is explicit and audited | – | DAT-12/13 | P1 |
| `PartOf` | Aggregate consistency | The root is `Versioned` (install check); one root version bump per flush | Versioned | DAT-11 | P0 |
| `AppendOnly` | Immutability of ENTRY and LOG rows | No UPDATE/DELETE outside the `mutable` allowlist; optional DB trigger generated by a migration helper | SessionHook | AUD-05, AUD-13 | P0 |
| `Sourced` | External identity and provenance | Unique (system, external_id); `provenance` ∈ {manual, import, integration, replay, migration}, set once (data provenance, distinct from the execution `Origin`) | – | DAT-04, INT-10/13 | P1 |
| `Owned` | Owner and owner unit for access depth | Owner unit id stamped at create via the L1 `OwnerUnitResolver` that `org` supplies at install; no primary unit → 422 `owned.no_primary_unit`; reassignment is an audited action with the post-image scope check (§4.4) | – | AUT-09, ORG-04 | P1 |
| `Hierarchical`, `Classified` | Trees and filing under trees | Cycle guard; a subtree move is one statement in one UoW, run under `uow.integrity`; `path` uses `COLLATE "C"` and delimiter-bounded range queries (§4.4 *Trees in scope*) | – | ORG-01/05 | P1 |
| `Scoped` | Maps a record's columns to access fields | Mapped columns indexed (guard); a TREE access field maps a node id column, never a copied path; parts cannot be Scoped; access-field names checked at install | – | DAT-13, ORG-04 | P0 (declaration; Contact needs it), P1 (rules) |
| `UnitOfWork`, factory | Transaction boundary; features as hooks | One session per UoW; never shared across tasks and never stored in a contextvar; only the owner commits; nested units join or raise; poisoned after a flush error; `expire_on_commit=False`, `lazy="raise"` by default; items are append-only lists with per-hook cursors; bounded rounds and event count; statement filters run on every execute; `integrity()` returns no rows | – | DAT-02/03 | P0 |
| `Check` | Domain validation returning a `Finding` | REASON stores the reason with the change | – | API-03, AUT-11 | P0 |
| `ConstraintCodes`, `ConstraintCode` | DB errors to stable codes; a module declares each named constraint's code as a `ConstraintCode` definition (v10, S5) | Integrity errors map by constraint name; an unmapped name is a 500 with a correlation id; driver text never reaches a client | NAMING | API-04, SEC-05 | P0 |
| `PlaceholderDef` | Values such as "me" or "today" inside stored criteria | L1 holds only the key; the defining package resolves it | – | AUT-09 | P0 (`{today}` for list filters, v10 P2), P1 |
| `compile_criteria`, `admits` | One condition; SQL is the evaluator, Python only for unflushed rows | NULL never matches except `empty`; a property test over generated rows, NULLs included, keeps them in agreement | Criteria | DAT-13 | P0 (list filters, with the property test; v10 C4/P2), P1 (stored criteria) |
| time guard | Refuses zone-less date casts on `timestamptz` and naive timestamp columns | See *Time model* | – | DAT-09, LOC-02 | P0 |

### 4.3 L3 Runtime (3.1 `i18n`, `settings`, `events`, `observability` · 3.2 `auditing`, `history` · 3.3 `outbox`, `inbox`, `jobs` · 3.4 `retention`)

Packages at one rank are siblings and never import each other. A lower or sibling package hands work to another through an L1 data class in `uow.items` (`AuditEntry` → auditing, `JobRequest` → jobs), never by import.

```python
# ── 3.1 events
class DomainEvent(BaseModel):
    name: ClassVar[str]; schema_version: ClassVar[int] = 1
    event_id: UUID; occurred_at: datetime; correlation_id: str; causation_id: str | None; ref: RecordRef | None = None
class RecordCreated(DomainEvent); class RecordUpdated(DomainEvent): changed: tuple[str, ...]
class RecordDeleted(DomainEvent); class StatusChanged(DomainEvent): machine: str; src: str; dst: str
class NodeMoved(DomainEvent): old_parent: str | None; new_parent: str | None   # v10 (C12): a `tree` record's parent_id changed
class AccessChanged(DomainEvent): kind (user_role|role_permission|membership|user_status); user_id | role_id
    # v10 (C18): moved here from identity; emitted in the same UoW by UserRole and RolePermission (identity), Membership (org) and
    # the user status change (access, UserStatusChange); the L5 approver re-resolve job subscribes (v5 V2)
class RecordEventsHook(SessionHook): rank = 50      # after_flush → items["events"]; also NodeMoved when a `tree` record's parent_id changes (v10)
class HandlerRegistry:
    def on(self, event: type[DomainEvent], handler, *, rank: int) -> None   # rank 60, same transaction: invariants only
    def subscribe(self, event: type[DomainEvent], topic: str) -> None       # async: becomes an outbox row on `topic`
# ── 3.1 settings
@dataclass(frozen=True)
class SettingDef(Definition): key; type; default; description_key; public = False; restart_required = False; validator; sensitivity = NORMAL
@dataclass(frozen=True)
class FeatureDef(Definition): key: str; default: bool = False; depends_on: tuple[str, ...] = ()
class SettingsVersion(Entity): version: int        # one row; bumped by every set(); read once per UoW to invalidate the cache
class Settings:  async def get(self, key) -> Any
                 async def effective(self, key) -> EffectiveSetting   # stored, running, pending_restart, overridden
                 async def set(self, uow, key, value) -> None         # validate → write → bump version → AuditEntry (old/new masked)
class Features:  def enabled(self, key: str) -> bool                  # config ceiling ∧ stored switch
    # v10 (P3; pending owner decision §8 row 64): until build step B17 there is no stored switch and no admin UI:
    # enabled = FeatureDef.default, capped by PlatformConfig.feature_ceiling (config-driven), so step 5 of §4.8 is real in the MVP
class UserPreference(Entity): user_id (pk); values: jsonb (locale, zone, theme, density, table layouts); version: int
    # v10 (C12): P1, build step B16; one row per user; `version`, bumped on every write, is the preferences_version of §4.8
# ── 3.1 i18n
class MessageCatalog: def text(self, key: str, locale: Locale, params: Mapping[str, Primitive]) -> str
    # ICU MessageFormat; params typed per key and checked in CI; fallback locale → language → en → key
# ── 3.1 observability
def configure_logging(config) -> None   # JSON lines: ts, level, logger, msg, correlation_id, causation_id, origin, actor_id
class RedactionFilter(logging.Filter)    # masks denylisted keys (secret, token, password, PERSONAL field names) and token-shaped values
class Metrics: def gauge(self, name: str, read: Callable[[], Awaitable[float]]); def counter(self, name: str) -> Counter
# ── 3.2 auditing
class AuditLog(Record, AppendOnly, PartitionedKey, Base, kind=RecordKind.LOG, read="platform.audit.read", retention="keep_forever"):   # v10 (P4)
    actor_id; actor_kind; actor_name; on_behalf_of; on_behalf_of_name; correlation_id; causation_id; origin: Origin
    action; ref; result (success|failed|denied); safe_meta (allowlisted keys, ≤ 4 KB)      # created_at is the time
class SecurityEvent(Record, AppendOnly, PartitionedKey, Base, kind=RecordKind.LOG, read="platform.security.read",   # v10 (P4)
                    retention="platform.security"):
    actor_id; actor_kind; kind (login_failed|denied_privileged|role_changed|...); safe_meta; ip; user_agent   # ip, user_agent: PERSONAL
class AuditScope:  def record(self, action: str, ref: RecordRef | None, **safe) -> None   # → items["audit"]
class AuditWriter(SessionHook): rank = 65; consumes = ("audit",)  # success rows, same transaction
class AuditSink:   # out of band: own small pool, separate connection
    @classmethod
    def current(cls) -> "AuditSink"                  # one per execution, set by the UoW owner; outside uow.items
    def defer(self, entry: AuditEntry) -> None       # failures, denials, security events
    async def flush(self) -> None                    # owner calls it after commit or rollback; one short transaction
# ── 3.2 history
class ChangeSet(Record, AppendOnly, PartitionedKey, Base, kind=RecordKind.LOG, read="platform.history.read",   # v10 (P4)
                retention="platform.history"):      # reads also need may(read) on the parent record
    record_type; record_id; op (create|update|delete); changes jsonb; actor_id; actor_kind; actor_name; correlation_id
class HistoryHook(SessionHook): rank = 40          # FieldDef.history allowlist; SECRET never; → items["history"]
class HistoryWriter(SessionHook): rank = 64; consumes = ("history",)   # merges to one row per record per UoW
    # a value over 1 KB is stored as its first 256 chars + sha256 of the whole
# ── 3.3 outbox
@dataclass(frozen=True)
class RetryPolicy: max_attempts: int = 8; backoff: Callable[[int], timedelta]   # default exponential, jitter, cap 1 h
                   classify: Callable[[BaseException], Literal["transient", "permanent"]]
@dataclass(frozen=True)
class OutboxTopic(Definition): key: str; handler: Callable; payload: type[BaseModel]; versions: frozenset[int]
                               retry: RetryPolicy; ordered: bool = False; retention: str = "platform.outbox"; permission: str | None = None
class OutboxMessage(Entity):
    id: UUID; topic; payload_version; payload; actor_snapshot; correlation_id; causation_id; dedupe_key; ordering_key
    status (pending|sending|sent|failed_retry|dead|not_permitted|parked); attempts; available_at; lease_until; last_error_code
    # unique (topic, dedupe_key) WHERE status IN ('pending', 'sending', 'failed_retry')
class Outbox:       def enqueue(self, uow, topic: str, payload: BaseModel, *, dedupe_key=None, ordering_key=None) -> UUID  # → items["outbox"]
class OutboxRelay(SessionHook): rank = 70; consumes = ("events", "outbox")   # rows + pg_notify('platform_outbox')
class OutboxWorker: async def run_once(self) -> int
                    async def replay(self, ctx, id: UUID) -> None   # needs platform.outbox.replay; audited; attempts = 0; same id
# ── 3.3 inbox
class InboxMessage(Entity):
    id; source; message_id; received_at; payload: bytes (≤ the source's cap, default 1 MiB); sensitivity: Sensitivity
    status (received|processing|processed|failed|dead); attempts; error_code      # unique (source, message_id)
class Inbox: async def accept(self, source: str, message_id: str, payload: bytes, *, sensitivity: Sensitivity) -> bool
    # own short UoW: INSERT … ON CONFLICT (source, message_id) DO NOTHING + JobRequest("platform.inbox.process"); False = duplicate
# ── 3.3 jobs
@dataclass(frozen=True)
class JobDef(Definition): key; payload: type[BaseModel]; payload_versions: frozenset[int]; handler: Callable; retry: RetryPolicy
                          timeout; queue: str = "default"; run_as: "system" | "initiator"; permission: str | None = None
                          single_flight: Callable[[BaseModel], str] | None = None   # payload → single_flight_key
@dataclass(frozen=True)
class QueueDef(Definition): key: str; concurrency: int   # worker slots per process for this queue
@dataclass(frozen=True)
class ScheduleDef(Definition): key; job; every: timedelta | None = None; cron: str | None = None; zone: str | None = None  # None → business_zone
                               misfire: "skip" | "run_once" = "skip"; on_gap: "raise" | "shift_forward" = "shift_forward"; on_fold: "earlier" | "later" = "earlier"
class ScheduleState(Entity): schedule_key (pk); next_run_at; last_scheduled_for
class JobRecord(Entity):
    id; key; queue; payload; payload_version; status (queued|running|succeeded|failed|cancelled); attempts; run_at
    lease_until; heartbeat_at; owner; started_at; finished_at; cancel_requested; dedupe_key; single_flight_key
    schedule_key; scheduled_for; actor_snapshot; correlation_id; causation_id; result_ref; error_code
    # unique (single_flight_key) WHERE status IN ('queued', 'running'); unique (schedule_key, scheduled_for)
    # unique (key, dedupe_key) WHERE status IN ('queued', 'running')
class JobQueue:  def enqueue(self, uow, key: str, payload: BaseModel, *, dedupe_key=None, run_at=None) -> None   # → items["jobs"]
class JobEnqueuer(SessionHook): rank = 70; consumes = ("jobs",)   # rows + pg_notify('platform_jobs')
class JobWorker: async def run_once(self) -> int; async def shutdown(self, grace: timedelta) -> None
# ── 3.4 retention
@dataclass(frozen=True)
class RetentionClass(Definition): key: str; keep: timedelta | None; action: Literal["purge", "archive"]   # keep=None: forever
# built in: keep_forever (None); platform.security, platform.history, platform.outbox, platform.inbox (keep from config); modules add their own, e.g. services contributes platform.idempotency (24 h, §4.6)
class LegalHold(Entity): ref | record_type; reason; placed_by; placed_at; released_at
class RetentionJob: async def run(self, uow) -> RetentionReport   # per RetentionTarget; partition drop or flagged DELETE
```

**Outbox rules.**
- Only an event whose type has a registered async subscriber becomes a row; other events end with the transaction.
- **Claim** is a short transaction of its own: `UPDATE … SET status='sending', lease_until=now()+lease, attempts=attempts+1 WHERE id IN (SELECT … WHERE status IN ('pending','failed_retry') AND available_at <= now() … FOR UPDATE SKIP LOCKED LIMIT n) RETURNING …`. A `sending` row whose lease expired is claimable again. The send runs outside any transaction; its outcome is written in another short transaction. Every time comparison uses DB `now()`, never the worker's clock.
- **Context.** The worker derives `origin=OUTBOX`, `correlation_id` from the row, `causation_id` = the message id, and the actor from `ActorResolver.resolve(actor_snapshot, require=topic.permission)`. A failed re-check is terminal `not_permitted`.
- **Outcome.** Success → `sent`. A transient error → `failed_retry` with `available_at` from `backoff`, until `max_attempts` → `dead`. A permanent error → `dead`. An unknown topic or payload version → `parked`, spending no attempt (a separate sweep sets it; the claim selects only known topics and versions).
- **Ordering.** Unordered by default. With `ordered=True` a row is claimable only if no older row with the same `ordering_key` is unsent; a `dead` row therefore blocks its key until it is replayed or skipped (audited).
- **Delivery** is at least once; a consumer deduplicates by message id. Replay keeps the id for that reason.

**Inbox rules.** `accept()` commits before any processing, so a duplicate costs one conflicting insert. Processing runs as the `platform.inbox.process` job and moves `received → processing → processed | failed → dead` under the job's retry policy. The payload belongs to the inbox (a `bytea` column, no L7 file store), carries a sensitivity class and a per-source size cap. Retention (`platform.inbox`) is at least the provider's redelivery window and longer than the `WebhookIn` replay window, so a redelivery is always recognised (INT-14).

**Job rules.**
- **Single flight** is the unique partial index on `single_flight_key`; a second enqueue gets the conflict and is skipped. No advisory locks.
- **Schedules.** A scheduler tick runs `UPDATE schedule_state SET next_run_at = :next WHERE schedule_key = :k AND next_run_at <= now()` and inserts the `JobRecord` with `(schedule_key, scheduled_for)`; the unique key makes concurrent ticks harmless. `every=` is an absolute duration added in UTC; `cron` is wall-clock time in `ScheduleDef.zone` (default `business_zone`), converted with `to_instant(on_gap, on_fold)`.
- **Run.** Claim as for the outbox, per queue up to `QueueDef.concurrency`; `heartbeat_at` and `lease_until` are extended while running. The handler runs in a UoW owned by the runner, which sets `succeeded` in the same transaction as the handler's writes. On failure the UoW rolls back and a short transaction records `error_code`, `attempts` and the next `run_at`.
- **Actor.** `ActorResolver.resolve(actor_snapshot, require=JobDef.permission)` at run time; an inactive initiator or a lost permission fails the job terminally with `job.actor_inactive` / `job.not_permitted`, no retry.
- **Cancel** sets `cancel_requested`; the handler checks it at safe points. On SIGTERM a worker stops claiming, waits up to the grace period, then exits; unfinished leases expire and the rows are claimed again.

**Audit and evidence rules.**
- Success audit is written by `AuditWriter` in the business transaction. Failures, denials and security events go to `AuditSink`, which survives rollback and writes after it on a separate connection. If the sink write fails, the error is logged (redacted) and counted; the response is unchanged.
- A mandatory trigger on `AuditLog`, `SecurityEvent` and `ChangeSet` (each once installed; `ChangeSet` from build step B1) refuses UPDATE and refuses DELETE unless `SET LOCAL platform.purge = 'on'`, which only the retention job (or a dedicated purge role) sets. The erasure path, if chosen (§8 row 20), adds a narrow `platform.erase` flag for PERSONAL columns.
- The three tables are partitioned by month on `created_at`, with the primary key (id, created_at) (`PartitionedKey`, v10 P4). `migrate` creates the partitions of the current month and N months ahead (default 3, `PlatformConfig.auditing.partitions_ahead`) and can be run at any time to extend them (`migrate --partitions`); from build step B3 the retention job also extends them daily. Purge drops a whole partition when it holds no held row; otherwise it deletes unheld rows under the purge flag.
- PRV-04: the audit and history stores can be queried by subject for a disclosure export; the export itself is audited.
- v8 (I7, L3 touch: indexes only): `SecurityEvent (kind, ip, created_at)`, `SecurityEvent (kind, (safe_meta->>'prefix'), created_at)` and `AuditLog (action, actor_id, created_at)` serve the security rate limits of §4.8, which count these rows.

**Retention precedence.** A legal hold blocks purge, hard delete and erasure. A hold on a ref covers its PART rows, attachments, ChangeSets and AuditLog rows. Retention is a minimum age before purge, never a deadline to keep editing. Soft delete only starts the purge clock. Each `RetentionTarget` purges its own store; the retention job calls them all and audits every run.

**Metrics** (`/metrics`, OPS-07/08, INT-12, AUD-12): outbox, job and inbox backlog per topic/queue/source; age of the oldest unsent or queued row; dead and parked counts; lease expiries; `AuditSink` failures; denied-privileged rate.

Reviewer note on I11 ("UserPreference / CFG-08 is P2") — not adopted in full because CFG-07 (user preferences: locale, zone, theme, table layout) is P1 in the PRD and stays in build step B16. `scope="user"` on `SettingDef` (scoped overrides, CFG-08) is dropped and is P2.

Reviewer note on I12 ("ICU MessageFormat via Babel") — not adopted as worded because Babel supplies CLDR plural rules and number/date formatting but no ICU MessageFormat parser. The catalog uses ICU syntax with a small parser (or PyICU) on top of Babel's CLDR data.

| Class | Responsibility | Invariants | PRD | P |
|---|---|---|---|---|
| `DomainEvent`, `HandlerRegistry`, `RecordEventsHook` | Typed events inside the transaction | Rank-60 handlers enforce invariants only; anything else subscribes async; a savepoint rollback discards its events; per-UoW cap | EVT-01/02 | P1 |
| `configure_logging`, `RedactionFilter`, `Metrics` | Structured operational logs and metrics | Every line carries the correlation id; redaction before output; logs are not audit | AUD-01, OPS-07/08 | P0 (logging), P1 (metrics) |
| `SettingDef`, `Settings`, `SettingsVersion`, `FeatureDef`, `Features`, `UserPreference` | Runtime settings, feature switches, preferences | `effective()` = stored, running, pending_restart; every set audited with masked values; version checked once per UoW; secret settings are references | CFG-02..07, CFG-09/10 | P0 (settings; `FeatureDef` + config-driven `Features`, pending owner decision §8 row 64), P1 (prefs), P2 (stored switches and their admin UI, CFG-08 overrides) |
| `MessageCatalog` | Translation lookup | ICU MessageFormat; typed params; CI fails if any error or Finding code lacks an `en` entry | LOC-01/03/04 | P0 keys, P1 translations |
| `AuditLog`, `AuditScope`, `AuditWriter`, middleware | Business and request audit | Allowlisted `safe_meta` ≤ 4 KB; success in the transaction; mandatory trigger; monthly partitions | AUD-03..07 | P0 |
| `AuditSink` | Failure and security records that survive rollback | Own connection and transaction; written after commit or rollback; every 403 leaves one `denied` AuditLog row, a privileged 403 also one `SecurityEvent` row (contract test; v4, M1) | AUD-02, AUD-05 | P0 |
| `SecurityEvent` | Security log | Every denial of a privileged operation writes one; `ip`, `user_agent` PERSONAL; class `platform.security` | AUD-02, IAM-09, AUD-12 | P0 |
| `ChangeSet`, `HistoryHook`, `HistoryWriter` | Entity change history | Only `history=True`; SECRET never; one row per record per UoW; long values capped with a hash; reads follow the parent's visibility and mask PERSONAL and higher | AUD-09, PRV-04 | P1 |
| `OutboxTopic`, `OutboxMessage`, `Outbox`, `OutboxRelay`, `OutboxWorker`, `RetryPolicy` | Reliable effects after commit | Outbox rules above; at least once; replay permissioned and audited | INT-09/11/12 | P1 |
| `Inbox`, `InboxMessage` | Deduplicated intake | Unique (source, message_id); own payload with sensitivity and cap; retention > replay window | INT-08, INT-14 | P1 |
| `JobDef`, `QueueDef`, `ScheduleDef`, `ScheduleState`, `JobRecord`, `JobQueue`, `JobWorker` | Durable jobs and schedules on PostgreSQL | Job rules above; DB `now()` for every lease and due time | JOB-01..10 | P1 |
| `RetentionClass`, `LegalHold`, `RetentionJob` | Purge by class across all targets | Precedence above; every run audited | AUD-10, AUD-13, PRV-03 | P1 (built-in `keep_forever`, trigger: P0) |

### 4.4 L4 Access (`identity`, `org`, `access`)

```python
# identity (4.1)
class UserStatus(StrEnum): INVITED = "invited"; ACTIVE = "active"; SUSPENDED = "suspended"; DEACTIVATED = "deactivated"
USER_EDGES = {INVITED: {ACTIVE, DEACTIVATED}, ACTIVE: {SUSPENDED, DEACTIVATED}, SUSPENDED: {ACTIVE, DEACTIVATED}, DEACTIVATED: set()}
    # a hand-written edge table plus a generated CHECK; identity (4.1) cannot import workflow (5.1)
class User(IntKey, Audited):  display_name; email (PERSONAL); status: UserStatus; status_changed_at; status_reason
                              locale; zone (validated IANA key)
    active = column_property(status == "active")          # derived and read-only; `status` is the only truth
    async def set_status(self, uow, to: UserStatus, *, reason: str) -> None
        # USER_EDGES only; leaving ACTIVE revokes every session in the same UoW; SecurityEvent user_status_changed; AccessChanged
        # v10 (C17): no last-admin guard here (identity 4.1 cannot import access 4.2); callers go through access.UserStatusChange
class ExternalIdentity(IntKey, Audited): user_id; issuer; subject   # unique (issuer, subject); never matched by email alone
class UserSession(Entity):                                 # server-side session behind the BFF cookie (§8 row 2)
    id_hash (pk: sha256 of the random cookie value); user_id; created_at; last_seen_at; idle_expires_at; absolute_expires_at
    ip (PERSONAL); user_agent (PERSONAL); csrf_hash; revoked_at; revoked_reason
class Sessions:
    async def open(self, uow, user: User, *, ip, user_agent) -> SessionCookie   # always a new id at login (rotation); SecurityEvent login_succeeded
    async def touch(self, uow, cookie: str) -> UserSession     # refuses revoked, idle-expired, absolute-expired, user not ACTIVE → 401
    async def revoke(self, uow, session_id, *, reason) -> None; async def revoke_all(self, uow, user_id, *, reason) -> int
    async def logout(self, uow, cookie: str) -> None           # revoke + clear cookie; SecurityEvent logout
    async def list(self, uow, user_id) -> list[UserSession]    # session list + revoke page (IAM-12, P1)
class Csrf:   def verify(self, request, session: UserSession) -> None   # header token on every unsafe method; 403 auth.csrf
class Role(IntKey, Audited, Deactivatable): key; label; system: bool   # system roles cannot be deleted (pending owner decision §8 row 28)
class UserRole(IntKey, Audited): user_id; role_id                      # unique pair; history on; SecurityEvent role_changed
class RolePermission(IntKey, Audited): role_id; key                    # unique (role_id, key); history on; SecurityEvent role_changed
# AccessChanged is declared in events (3.1) since v10 (C18), because org (4.1) emits it too and siblings never import each other
class ServiceIdentity(IntKey, Audited, Deactivatable): key; label; scopes: frozenset[str]   # scopes ⊆ SERVICE_SCOPE_ALLOWLIST
class ApiKey(IntKey, Audited): service_id; prefix (unique, shown); secret_hash (HMAC-SHA-256, pepper from a SecretRef)
                               expires_at; revoked_at; last_used_at   # at most two unrevoked keys per service (rotation overlap)
@dataclass(frozen=True)
class PrincipalRef: kind: Literal["user", "service", "role", "unit", "everyone"]; id: str | None   # ids are unique only within a kind
class Principal:  async def resolve(self, request) -> Actor
    # session cookie (Sessions.touch + Csrf on unsafe methods) or API key (lookup by prefix, constant-time compare,
    # expiry and revocation checked, last_used_at updated); refuses a non-ACTIVE user or inactive service on every call (IAM-05)
class Provisioning:
    async def invite(self, uow, email, *, roles: Iterable[str]) -> tuple[User, str]   # INVITED + a one-time invite link, shown once
        # v10 (P5; pending owner decision §8 row 62): the link binds (issuer, subject) at the OIDC callback (*Invitations* below)
    async def jit(self, uow, issuer, subject, claims) -> User   # off by default; when on, creates INVITED with no roles (pending owner decision §8 row 27)
class Invitation(Entity): token_hash (pk: sha256 of 256 random bits); user_id; expires_at (default 7 days); used_at; created_by
    # v10 (P5; pending owner decision §8 row 62): single use; creation and use audited
# org (4.1)
class OrgUnit(Record, Hierarchical, IntKey, Audited, Versioned, Deactivatable, Base, record_type="org.unit", kind=RecordKind.MASTER,
              label="Unit", title_field="name", read="org.unit.read", tree={"label_field": "name"}): code (unique); name
    # v10 (P11): a read-only record type in the MVP (write=None, so no write route until build step B4); REF and TREE checks and the
    # flat unit picker read it through the record router
    async def deactivate(self, uow, *, reason, move_to: int | None = None) -> None
        # refused with org.unit_in_use while it has active children, active memberships or owned records, unless move_to is given
class Membership(IntKey, Audited): user_id; unit_id; primary: bool; valid_from: date; valid_until: date | None   # history on
    # EXCLUDE USING gist (user_id WITH =, daterange(valid_from, valid_until, '[]') WITH &&) WHERE (primary)
class OrgOwnerUnits(OwnerUnitResolver): ...   # L1 protocol; returns the owner's current primary unit id, or None
class OrgRootSeed(SeedContributor): key = "org.root"   # v10 (P11): creates one root unit (code "root") when none exists; idempotent
# access (4.2)
@dataclass(frozen=True)
class PermissionDef(Definition): key: str; label_key: str; group: str; parent: str | None = None
                                 requires_feature: str | None = None; privileged: bool = False
class PermissionStore:  async def sync(self, defs) -> SyncReport
    # idempotent; adds definitions; a RolePermission whose key is no longer defined is kept, inert, and reported; never deletes a grant silently
class UserStatusChange:   # v10 (C17): the one user status command; GrantGuard.check_admin_kept, then User.set_status, same UoW
    async def change(self, uow, user_id: str, to: UserStatus, *, reason: str) -> None
class GrantGuard:       # the one Check run by every path that changes who holds what
    async def check_grant(self, uow, actor: Actor, role_id, keys: Iterable[str]) -> None   # access.escalation
    async def check_admin_kept(self, uow) -> None                                           # access.last_admin
async def authorize(ctx: ExecutionContext, key: str) -> None
    # 403 permission.denied; AuditSink `denied` AuditLog row always; SecurityEvent denied_privileged if the key is privileged
class EffectivePermissions: async def of(self, actor: Actor) -> frozenset[str]
    # user: RolePermission keys of ACTIVE roles via UserRole, plus delegated keys (see Delegation); service: its scopes
    # resolved per request (pending owner decision §8 row 26)
class AccessActorResolver(ActorResolver): ...   # L1 protocol, implemented here (needs identity and permissions)
@dataclass(frozen=True)
class AccessField(Definition): key: str; kind: FieldKind; tree: str | None = None   # TREE: values are node ids, e.g. "unit" → org.unit
    # v10 (P1, S3): the platform field AccessField("unit", FieldKind.TREE, tree="org.unit") is contributed by the platform org
    # manifest, which bootstrap (8.3) assembles; platform access-field keys carry no prefix, a module's own do ("assets.category")
class AccessRule(IntKey, Audited):           # persisted, history on, edited by access admins only
    principal: PrincipalRef                  # kind "role" or "everyone" only; user-level exceptions are ResourceGrants
    record_type: str | Literal["*"]; action: Literal["read", "write", "delete", "approve", "export"]
    effect: Literal["grant", "restrict"]; criteria: Criteria; valid_until: datetime | None
    # grant: criteria = the rows the principal may reach; restrict: criteria = the rows the restriction KEEPS
class DepthPreset(StrEnum): NONE; OWN; UNIT; UNIT_AND_CHILDREN; ALL      # named Criteria; each level includes OWN
class ScopePolicy(Protocol): async def criteria(self, ctx, record_type, action) -> ColumnElement[bool] | Literal["all", "none"]
class RuleScopePolicy(ScopePolicy): ...      # implements the combination formula below
class DataFilter(StatementFilter):           # L1 protocol; registered with the UnitOfWorkFactory at install
    def apply(self, stmt, uow, options): ...  # with_loader_criteria for ORM entities + FROM inspection for Core and text()
        # v6 (I9, L0–L5 touch): options["platform_scope_action"] ∈ {"read", "export"} picks the scope action; default "read"
    def disabled(self, uow, *, reason: str, require: str) -> AsyncContextManager[None]   # admin bypass that returns rows; audited
class GrantContributor(Protocol): def extra(self, ctx, record_type, action) -> Select | None   # implemented higher (work items)
class RecordAccess:
    async def may(self, ctx, ref: RecordRef, action: str = "read") -> bool   # SELECT 1 … WHERE key = :id AND <scope(action)>
    async def require(self, ctx, ref: RecordRef, action: str = "read") -> None   # the 404/403 contract below
    async def check_post_image(self, uow, entities: Iterable[Any], action: str = "write") -> None   # after flush; 403 scope.write_out_of_scope
    def visible_ids(self, ctx, record_type: str, action: str = "read") -> Select  # for children, search, files, timeline
    def allowed_columns(self, ctx, record_type: str, actions: Iterable[str]) -> Mapping[str, ColumnElement[bool]]   # `_allowed` in one list query
class ResourceGrant(IntKey, Audited): ref: RecordRef; principal: PrincipalRef; actions: frozenset[str]
                                      granted_by; valid_until; revoked_at; revoked_by   # P2; history on
class Delegation(IntKey, Audited):   # persisted, history on; SecurityEvent delegation_created / delegation_revoked
    delegator_id; delegate_id; scope: Literal["approvals", "permissions"]; keys: frozenset[str]   # required, non-empty, no "*"
    starts: date; ends: date (inclusive, business zone); revoked_at; revoked_by
class FieldPolicy:
    def mask(self, ctx, rt: RecordType, field: FieldDef, value: Any) -> Any        # SECRET never serialized; v10: masked → null + `_masked`
    async def reveal(self, ctx, ref: RecordRef, field: str) -> Any                # may(read) first; reveal permission, else 403
                                                                                  # field.reveal_denied; rate-limited; one AuditLog row
    def may_write(self, ctx, rt: RecordType, field: FieldDef) -> bool             # P2
    def may_query(self, ctx, rt: RecordType, field: FieldDef) -> bool             # v10 (C2): true when the actor holds field.reveal;
                                                                                  # the field stays masked in the result
@dataclass(frozen=True)
class RuleMatch: source: Literal["role_grant", "role_restriction", "global_restriction", "assignee", "resource_grant",
                                 "delegation", "no_rule"]
                 rule_id: str | None; principal: PrincipalRef | None; matched: bool      # ids and booleans only, never row data
class Explain:  async def why(self, user_ctx, ref: RecordRef, action: str) -> list[RuleMatch]   # "why can X see this?"
# SoD moved to workflow (5.1) in v4: it needs the actor of an earlier edge from TransitionLog (I7)
```

**Access stack.** Every check runs in this sequence. Each step can only narrow, except where a later source adds rows inside step 3.

| # | Step | Failure | Where enforced |
|---|---|---|---|
| 0 | Authentication: a valid session or API key, an ACTIVE user or an active service; CSRF on unsafe methods | 401 (403 `auth.csrf`) | global HTTP dependency → `Principal`; explicit public-route list plus the signature-authenticated route class (CSRF-exempt, §4.8); `/metrics` is not an app route (internal listener, §4.8) |
| 1 | Feature switch for the operation | 404 `feature.disabled` (shown in the UI as "unavailable", not "forbidden") | `Features` |
| 2 | Function permission (`RolePermission` of active roles ∪ delegated keys; direct user grants are AUT-12, P2, not designed) | 403 `permission.denied` | `authorize` in every service method (coverage guard) |
| 3 | Data scope = the combination formula below (role rules, global restrictions, `GrantContributor`s, record grants) | 404 if not readable; 403 if readable but the action is out of scope | `DataFilter` in SQL **and** `RecordAccess.may` (also SQL) for get, write and bulk |
| 3b | Post-image: after the write, the row must still be in the actor's write scope | 403 `scope.write_out_of_scope`, UoW rolled back | `RecordAccess.check_post_image` from `CommandService`, actions and `transition` |
| 4 | Field policy: masking on read, refusal of an echoed `_masked` on write (v10, pending owner decision §8 row 61), per-field write | masked, or 403 `field.read_only` / 422 `field.mask_token` | serializer, `CommandService` |
| 5 | Domain checks, including SoD (workflow 5.1) and delegation limits | 422 or 409 `NeedsDecision` | `Check`s at the edge or command |

PART and polymorphic children (files, comments, history, work items) follow their parent through `visible_ids`. They never carry rules of their own.

**Combination formula** (v4 B4; pending owner decision §8 row 24). For actor *a*, Scoped record type *T* and action *x*, with the sets below:

- `R(a,T,x)` = the active roles of *a* that hold the function permission for *x* on *T* (a role's rules count only for actions that role itself grants);
- `G_r` = OR of the criteria of the `grant` rules of role *r* for (*T* or `*`, *x*); none → FALSE;
- `K_r` = AND of the criteria of the `restrict` rules of role *r* for (*T* or `*`, *x*); none → TRUE;
- `K_glob` = AND of the criteria of the `restrict` rules with principal `everyone`; none → TRUE;
- `G_all` = OR of the `grant` rules with principal `everyone`, applied only if `R(a,T,x)` is non-empty; none → FALSE;
- `A` = OR of every `GrantContributor.extra` (assignee grants); `RG` = the record grants for *a* (P2), each only for actions *a* holds at step 2;

```
S(a, T, x)     = ( ⋁_{r ∈ R(a,T,x)} (G_r ∧ K_r)  ∨  G_all  ∨  A  ∨  RG ) ∧ K_glob
scope(a, T, read) = S(a, T, read)
scope(a, T, x)    = S(a, T, read) ∧ S(a, T, x)      for x ∈ {write, delete, approve, export}   (every action implies read)
```

- A restriction attached to role *r* narrows only *r*'s grants: Clerk's restriction never narrows what Auditor grants. Restrictions with principal `everyone` narrow every path, assignee and record grants included.
- A Scoped type with no rule that matches → `none` (deny by default). A type that is not Scoped → `all` (step 2 alone decides).
- A condition on an access field that *T* does not map is FALSE. In a `*` grant it grants nothing on *T*; in a `*` restriction it keeps nothing, so saving a `*` restriction lists the types it would empty.
- `SYSTEM` actors have scope `all`. A `SERVICE` actor has no roles: its scope is `(G_all ∨ RG) ∧ K_glob` when its scopes hold the key for *x*.
- A property test generates actors, rules and rows and compares `scope` in SQL with a brute-force evaluation of this formula; the truth table below is a fixed regression test.

**Truth table** (record type `Note`, Scoped on `region`; Clerk holds `note.read`, `note.manage`, `note.approve` with grant `all` for each action and restriction keep `region = East`; Auditor holds `note.read` with grant `all`; global restriction keeps `confidential = false` unless stated).

| # | Roles | Row | Action | Result | Why |
|---|---|---|---|---|---|
| 1 | Clerk | East | read | allowed | G ∧ K true |
| 2 | Clerk | West | read | 404 | K_Clerk false, no other path |
| 3 | Clerk + Auditor | West | read | allowed | Auditor path; Clerk's restriction is local |
| 4 | Clerk + Auditor | West | write | 403 | readable via Auditor; write roles = {Clerk}, K_Clerk false |
| 5 | Clerk + Auditor | East | write | allowed | Clerk path |
| 6 | Auditor | East | write | 403 at step 2 | no `note.manage` |
| 7 | Clerk | region NULL | read | 404 | NULL never matches (K false) |
| 8 | Auditor | West, confidential | read | 404 | K_glob false |
| 9 | Clerk, assignee of an open work item | West | read | allowed | `A` path, inside K_glob |
| 10 | Clerk, assignee | West, confidential | read | 404 | K_glob also narrows `A` |
| 11 | Clerk with no grant rule on `Note` | East | read | 404 | no matching rule → none |
| 12 | Auditor; `*` grant `region = East` instead of `all` | `Task` (Scoped on `unit` only) | read | 404 | unmapped field → FALSE |
| 13 | Auditor, delegate of a Clerk user (approvals: `note.approve`) | East | approve | allowed, `on_behalf_of` = the Clerk user | delegated key ∩ delegator's keys; delegator's scope |
| 14 | Auditor, same delegation, delegator now SUSPENDED | East | approve | 403 at step 2 | delegator not ACTIVE |

**404/403 contract** (I6; pending owner decision §8 row 30). `require(ref, x)`, after step 2 passed:

- the row does not exist, or `¬may(read)` → **404** `record.not_found`;
- `may(read) ∧ ¬may(x)` → **403** `scope.action_denied` (the actor already sees the row, so 403 reveals nothing);
- missing and concealed produce the same bytes: same status, `type`, `title`, `code`, `detail` (null), `instance` (the requested path) and headers; only `correlation_id` differs. A contract test compares the two bodies minus `correlation_id`. Timing is not promised.
- Every custom `Action` and `Edge` declares one `scope_action` (default `write`; approval edges `approve`), and `transition` calls `require(ref, edge.scope_action)` before the edge policies (§4.5).

**Post-image check** (I5). `may(write)` sees the row before the change. After the flush, `CommandService`, the action runner and `transition` call `check_post_image` with the written rows (SQL `may(write)` on the new values; `admits()` only for a create that is not yet flushed). A failure is 403 `scope.write_out_of_scope` and the UoW rolls back, so a write can neither move a row out of the actor's scope nor plant one in a unit the actor cannot reach. Owner reassignment (`Owned`) and unit moves run the same check.

**Integrity reads** (I4). Uniqueness checks, tree cycle and descendant checks, path rewrites, last-admin counts and unit-in-use counts must see every row, but must not hand hidden rows to the actor. They use `uow.integrity(reason)` (L2), which runs statements with `execution_options(platform_integrity=reason)`; every `StatementFilter` skips such statements. It offers `exists`, `count` and DML `execute` only, never rows, and needs no permission. Permitted callers are listed in the architecture test: `Check` implementations, `Hierarchical`, `GrantGuard`, `OrgUnit.deactivate`, `NumberService`, `DocumentFlow.open_amount`/`link` (v5, I9). A finding raised from one carries its code only and fires before the DB constraint, so the client never sees a constraint name. `DataFilter.disabled(require=…)` stays the admin bypass that returns rows; it is audited.

**Trees in scope** (v4 B3, I11; pending owner decision §8 row 25). A TREE access field maps to a **node id column** (`unit_id`, `owner_unit_id`, `category_id`), never to a copied path. `child_of` and the `UNIT_AND_CHILDREN` preset compile to `col IN (SELECT id FROM <tree> WHERE path = :p OR (path >= :p || '.' AND path < :p || '/'))`: the delimiter stops `"12.5"` from matching `"12.57"`, and with `path COLLATE "C"` under a plain btree the range uses the index under asyncpg's generic plans, which `LIKE :param` does not. Where ltree is allowed, `path <@ :p` with GiST replaces the range. A reparent rewrites only the tree table, so scope follows the move at once. Rejected alternative: stamping the path on every Scoped row and re-stamping on `NodeMoved` in the same UoW under an integrity bypass; it copies the truth into every table and drifts when a re-stamp step is missed.

**NULL semantics** (I12). Every operator except `empty` is FALSE when the column is NULL, in SQL and in `admits()` alike: `compile_criteria` emits `col IS NOT NULL AND …` (so `!=` and `not_in` never yield SQL NULL), and the property test includes NULL values. Because a restriction keeps rows, a NULL on a restricted field means the row is not kept (fail closed). `Owned` stamping requires a primary unit: `OwnerUnitResolver` returning None refuses the create with 422 `owned.no_primary_unit`.

**Delegation** (I8; pending owner decision §8 row 29). A `Delegation` is a persisted, audited record created by the delegator or an access admin; `keys` is required. At use, the effective delegated keys are `keys ∩ EffectivePermissions(delegator)` computed **now**, and the delegator must be ACTIVE; for those keys the data scope is the delegator's. `Actor.on_behalf_of` is set only when the delegated path is the one that matched. No chains: a delegate's delegated keys are never delegated again. SoD compares both `actor` and `on_behalf_of`.

**Field policy** (v4 I9; §8 rows 31, 60; pending owner decision §8 row 61). PERSONAL and higher are masked for every actor in every output (§8 row 60). A holder of the field's reveal permission (`FieldDef.reveal`) sees `revealable=true` and gets the value only through `reveal()` (`POST …/reveal`, §4.9.6). *Wire form* (v10; pending owner decision §8 row 61): a masked value is `null`, and each record carries `_masked`, the list of its masked field names, declared in OpenAPI on `RecordOut`; so no mask token is a string a client could echo back. A write body that carries `_masked` (a read body sent back) is refused with 422 `field.mask_token`; an explicit `null` on a masked field is a deliberate clear, accepted only where the field is nullable, and forms send only dirty fields. `may_query` = the actor holds the field's reveal permission; the field stays masked in the result. Search, filter, sort and group on a masked field are offered only where `may_query` is true; `/meta` hides them otherwise. Masking applies to every output: API, export, print formats, templates and emails, search snippets, `Delivery` params, finding and `ConstraintCodes` params, history. `reveal()` runs `may(read)` first, then checks the reveal permission (else 403 `field.reveal_denied`), is rate-limited, and writes one AuditLog row.

**Scope outside the request path** (I10). A notification is read by its recipient, so `RecipientResolver` results are filtered by `Recipients.permitted(user, ref)` (§4.7: ACTIVE ∧ feature ∧ read key ∧ `may(read, ref)`) evaluated **as each recipient**; a recipient who fails is recorded as `Delivery.decision = not_permitted` (NTF-06). A `run_as="system"` job may produce no user-facing output except through that per-recipient filter; exports run as their initiator; a scheduled report is authorized by its initiator but each copy is evaluated and rendered as its recipient (§4.7, §8 row 45); the exporter refuses a SYSTEM actor (`access.system_output`).

**Statement coverage** (I7, M4). `DataFilter` is a `StatementFilter` (L1 protocol) that the `UnitOfWorkFactory` (L2) attaches to the session's `do_orm_execute`, which sees every statement executed through the session, Core `select(table)` and `text()` included. ORM entities get `with_loader_criteria`; for Core statements the filter inspects the FROM tables and adds the scope criteria; a `text()` statement is refused (fail closed) unless it carries `platform_integrity` or an explicit `platform_unscoped=reason` option listed by the architecture test. `install()` refuses a `FieldDef.expr` or `column_property` aggregate that reads a Scoped table.

**Administration guards** (I2; pending owner decision §8 row 28). `GrantGuard` runs on every path that changes who holds what: `RolePermission` add/remove, `UserRole` add/remove, `Role` deactivate, user status change (through `UserStatusChange`, v10 C17), `Delegation` create. *Escalation*: the grantor must hold every key granted; a privileged key also needs `access.grant_privileged`; editing a role the grantor holds counts as a self-grant and is refused. *Last administrator*: an administrator is an ACTIVE user holding `platform.access.manage` through an ACTIVE role; after any of those changes at least one must remain (counted under `uow.integrity`), else 409 `access.last_admin`. The system administrator role holds explicit keys kept by `sync`, never a wildcard. *Bootstrap*: CLI `create-admin --issuer … --subject …` creates or activates one user with the system administrator role, idempotently, audited with `origin=CLI` (IAM-10).

**Invitations** (v10, P5; pending owner decision §8 row 62). `Provisioning.invite` creates an INVITED user and an `Invitation` and returns a link `/auth/invite/<token>`, which the users page shows once for the admin to pass on (email delivery arrives with build step B13). `GET /auth/invite/{token}` (public route class, §4.8) checks the token: unknown, used or expired → 401 `auth.login_failed`, the same bytes as any failed sign-in. A valid token's hash goes into the server-side login state and the OIDC flow starts. At `GET /auth/callback`, when the login state carries an invite and no `ExternalIdentity` exists for (issuer, subject), one UoW creates that `ExternalIdentity` for the invited user, sets `used_at`, moves the user INVITED → ACTIVE and writes one AuditLog row `user.invite_accepted` and one SecurityEvent `invite_accepted`. An (issuer, subject) already bound to another user, or an invited user who is no longer INVITED, is refused (401 `auth.login_failed`). Email is never used to match. Alternative (row 62 b): the admin enters issuer and subject, as `create-admin` does.

**One evaluator.** Stored criteria have one evaluator: SQL. `may()` runs `SELECT 1 FROM t WHERE key = :id AND <compiled criteria>`; `admits()` in Python is used only for rows not yet flushed (a create), or the caller flushes first. The session identity map returns cached objects without loader criteria, so every by-id read goes through `may()` (or a `populate_existing()` query), never a bare `session.get()`. A list computes `_allowed` as columns of the same query (`allowed_columns`), not one `may()` per row.

**No leaks through findings or history.** A finding about rows outside the actor's scope (a duplicate held in another unit, say) carries its code only: no ids, names or counts. Finding params pass `FieldPolicy` like any other output. The history read path masks PERSONAL and higher with the same policy.

**Security events** emitted by L4 (kinds of the L3 `SecurityEvent`): `login_succeeded`, `login_failed`, `logout`, `session_revoked`, `user_status_changed`, `role_changed`, `api_key_created`, `api_key_rotated`, `api_key_revoked`, `api_key_invalid` (rate-limited per prefix and IP, SEC-08), `delegation_created`, `delegation_revoked`, `denied_privileged`, `scope_bypass`. Every 403 also leaves one `denied` AuditLog row through `AuditSink` (M1).

| Class | Responsibility | Invariants | PRD | P |
|---|---|---|---|---|
| `User`, `UserStatus`, `ExternalIdentity`, `Principal`, `Provisioning`, `Invitation`, `UserStatusChange` | Application accounts mapped from OIDC | Mapping by (issuer, subject); one status machine, `active` derived; leaving ACTIVE revokes all sessions; invite by default, the invite link binds (issuer, subject) once (pending owner decision §8 row 62), JIT off; status changes guarded by the last-admin check in access (v10, C17); inactive accounts refused on every call | IAM-01..07, IAM-10 | P0 |
| `UserSession`, `Sessions`, `Csrf` | BFF session | Id rotated at login; idle and absolute expiry; CSRF on unsafe methods; logout revokes; list and revoke page P1 | IAM-02/08/12, SEC-04 | P0 (list P1) |
| `Role`, `UserRole`, `RolePermission`, `PermissionDef`, `PermissionStore`, `GrantGuard` | Function permissions | Child key only counts with its parent; grants audited with history; no escalation; last administrator kept on all five paths; `sync` never deletes a grant | AUT-01..08 | P0 |
| `ServiceIdentity`, `ApiKey` | Machine callers with scoped keys | HMAC hash + unique prefix; plaintext shown once; two-key rotation overlap; expiry, revocation, `last_used_at`; scopes ⊆ allowlist, never identity management | AUT-10, INT-04/05, SEC-08 | P1 |
| `authorize`, `EffectivePermissions` | Deny by default | Every service method declares a key (guard); resolved per request, so a revoked grant ends at the next request | AUT-05/07, API-11 | P0 |
| `OrgUnit`, `Membership`, `OrgOwnerUnits`, `OrgRootSeed` | Internal structure | Cycle prevention; memberships time-bounded, audited with history, one primary at a time; no orphans: deactivation refused while in use unless moved | ORG-01/02/05/07 | P0 (`org.unit` read-only record type and the root seed, v10 P11), P1 |
| `AccessField`, `AccessRule`, `DepthPreset`, `RuleScopePolicy`, `DataFilter` | Row access | Combination formula; NULL never matches except `empty`; TREE fields are node ids; fail closed when a statement touches a Scoped type; bypass audited; at most ~5 conditions per rule | AUT-09, ORG-04, DAT-13 | P1 (`DataFilter` with the trivial policy and `AccessField` declarations: P0, v10 P1) |
| `RecordAccess`, `GrantContributor` | Per-record checks; children follow parent | 404/403 contract with identical bytes for missing and concealed; post-image check; `may()` is SQL; no bare `session.get()` | AUT-09, PRV-02 | P0 (`require` and `check_post_image` with the trivial policy, tested under a test `ScopePolicy`; v10 P9), P1 |
| `ResourceGrant` | Share one record | Persisted; the sharer's rights re-checked at use; revocable; expiry; audited; inside `K_glob` | AUT-09 | P2 |
| `Delegation` | Time-limited acting-for | Persisted and audited; keys required; delegated ∩ delegator's current keys, delegator ACTIVE; delegator's scope; no chains | AUT-13 | P1 approvals / P2 permissions |
| `FieldPolicy` | Masking, reveal, field write | Masked for every actor (§8 row 60), as `null` plus `_masked`; query on a masked field only with the reveal permission, the result still masked; an echoed `_masked` refused on write; masking on every output; reveal audited and rate-limited | PRV-01/02, AUD-06 | P0 mask and reveal (pending owner decision §8 row 61) / P2 write |
| `RuleMatch`, `Explain` | "Why can X see this?", "view as user" | Returns rule ids and booleans only; rows only if the admin may read them; every call audited | AUT-14 | P2 |

AssigneeGrant note (M8): an assignee that is a role or a unit widens read to every holder of that role or member of that unit; work kinds that need narrower reach assign a user. v5 (I4, L0–L4 touch): an approval work item also contributes the action it exists for (`approve`) on that one record, inside `K_glob` and still needing the function key (pending owner decision §8 row 33).

### 4.5 L5 Behaviour (5.1 `workflow` · 5.2 `numbering`, `work` · 5.3 `documents`, `approval`)

v5 (I2): three ranks. workflow (5.1) declares the protocols every other L5 package implements; numbering and work (5.2) implement them and may import workflow; documents and approval (5.3) may import all three. Implementations are registered at `install()`; workflow never imports a higher package.

```python
# workflow (5.1)
class UseWrite(Enum): WRITE = "record.write"     # v5 (B2): the explicit fallback to RecordType.write; listed in the install report
@dataclass(frozen=True)
class Edge: src: str; dst: str; action: str; label_key: str; permission: str | UseWrite   # v5 (B2): required, no default
          requires_reason: bool = False; checks: tuple[Check, ...] = ()
          scope_action: str = "write"     # v4 (I6): the data-scope action `transition` requires; approval edges use "approve"
@dataclass(frozen=True)
class EdgeAuthority: kind: str; id: str   # v5 (B1): who fires an edge for the caller, e.g. ("approval", instance id); opaque to workflow
class EdgePolicy(Protocol):               # v5 (I2): implemented by the approval gate, SoD and edge checks; registered at install()
    async def refusal(self, uow, entity, edge: Edge, *, via: EdgeAuthority | None) -> Finding | None
class TransitionHook(Protocol):           # v5 (I2): implemented by numbering, work, documents, approval; ranked
    rank: int
    async def on_transition(self, uow, entity, edge: Edge, log: "TransitionLog") -> None   # inside transition's UoW, before check_post_image
class StateLock(Protocol):                # v5 (B3): states in which a record and its PART children refuse edits
    def locked(self, record_type: str) -> Mapping[str, Mapping[str, frozenset[str]]]   # machine → state → editable allowlist
class EditLockHook(SessionHook): rank = 20   # union of every StateLock; resolves a PART's root through __part_of__ (as rank 30 does)
class StateMachine:
    def __init__(self, name: str, field: str, edges: Iterable[Edge], *, initial: str, terminal: Iterable[str] = ()) -> None
        # v5 (M4): install checks that a terminal state has no outgoing edge; a reopen is an edge out of a non-terminal state, or a Revisioned amendment
    async def allowed(self, uow, entities: Sequence[Any]) -> Mapping[str, list[tuple[str, str | None]]]
        # v5 (M1): async and batched: one query through RecordAccess.allowed_columns, then EdgePolicy.refusal per edge;
        # per record: action id + refusal reason (None = allowed); a gated edge appears as its decide action (B1)
    async def transition(self, uow, entity, action: str, *, expected_version: int, reason: str | None = None,
                         ack: Ack | None = None, idempotency_key: str | None = None,
                         via: EdgeAuthority | None = None) -> "TransitionLog"
        # v5 (I1): SELECT … FOR UPDATE on the record
        # → a TransitionLog row with this (record, actor, idempotency_key) exists → the replay still runs edge.permission and
        #   RecordAccess.require(ref, read) (v10, C23), then returns that row; nothing else runs
        #   (same key, other action → 409 idempotency.key_reused)
        # → expected_version ≠ version → 409 record.stale
        # → edge.permission (UseWrite.WRITE → RecordType.write) → RecordAccess.require(ref, edge.scope_action)
        # → every EdgePolicy.refusal (gate, SoD, edge checks) → write status, bump version
        # → TransitionHook.on_transition in rank sequence → check_post_image → TransitionLog → StatusChanged
        # v6 (I4, L0–L5 touch): `ack` is compared as bind_digest(finding, target="<type>:<id>@<expected_version>")
    async def import_status(self, uow, entity, state: str, *, reason: str) -> None
        # v5 (M5): a create with a non-initial status is refused (422 workflow.initial_state); only a Sourced record with
        # provenance import, replay or migration may take a historical status here; privileged key platform.workflow.import_status;
        # one TransitionLog row with action "imported" and one AuditLog row
class Stateful(Capability): capability = "stateful"; kwargs = ("machines",)   # verifies columns; adds none
class TransitionLog(Record, AppendOnly, IntKey, Entity, Base, kind=RecordKind.LOG, read="platform.workflow.read"): record_type; record_id; machine
    src (NULL = the create row, v5 M3); dst; action; actor_id; actor_kind; on_behalf_of; reason
    ack_digests; record_version; idempotency_key; correlation_id   # v5 (M3, I1); v10 (C9): `at` dropped, created_at is the time
    # unique (record_type, record_id, actor_kind, actor_id, idempotency_key) WHERE idempotency_key IS NOT NULL
class SoD:      def distinct(edge_a: str, edge_b: str, *, code="sod.same_actor") -> Check    # staticmethod; an EdgePolicy; moved from access in v4 (I7)
    # v5 (I5): reads actor and on_behalf_of of the LATEST TransitionLog row of edge A for the record (a re-submit writes several);
    # refuses B if either equals the current actor or its on_behalf_of
# numbering (5.2)
class GapPolicy(StrEnum): GAPS_ALLOWED = "gaps"; NO_REUSE = "no_reuse"; GAPLESS = "gapless"
@dataclass(frozen=True)
class NumberSeries(Definition): key: str; pattern: str            # "REQ-{yyyy}-{seq:05}" or "{parent.number}-{seq:02}"
    reset: Literal["never", "year", "month"] = "never"; gap_policy: GapPolicy = NO_REUSE; assign_on: Literal["create", "submit", "post"] = "create"
    date_field: str | None = None     # v5 (I7d): a DATE field that drives {yyyy}/{mm} and the reset period; None = Clock.today() (pending owner decision §8 row 35)
class NumberCounter(Entity): series; period; partition; next_value   # v5 (I7a): pk (series, period, partition)
    # period = "" | "2027" | "2027-01" from reset; partition = the rendered non-seq tokens of the pattern, e.g. the parent number
class NumberService:  async def next(self, uow, series: str, *, record: Any, at: date | None = None) -> str
                      async def peek(self, uow, series: str, at: date) -> str       # preview, never reserves
    # INSERT … ON CONFLICT (series, period, partition) DO UPDATE SET next_value = next_value + 1 RETURNING next_value
class Sequenced(Capability): capability = "sequenced"; kwargs = ("series", "field")
class NumberingHook(TransitionHook): ...   # assign_on="submit"|"post": takes the number on that edge
# work (5.2)
@dataclass(frozen=True)
class Assignee: user: str | None = None; role: str | None = None; unit: str | None = None   # v10 (C12): exactly one set; maps to the three columns
class WorkItem(Entity): id; kind; ref; machine; state      # v5 (I3): the (machine, state) the item belongs to; NULL only for kinds declared close="explicit"
    assignee_user; assignee_role; assignee_unit             # CHECK (num_nonnulls(assignee_user, assignee_role, assignee_unit) = 1)
    claimed_from; claimed_at; title_key; params; due; priority; status (open|done|cancelled); outcome; closed_by; closed_at
class WorkItems:      async def open(self, uow, kind: str, ref: RecordRef, *, to: Assignee, machine: str | None, state: str | None,
                                     due: date | None = None) -> str                 # emits WorkItemOpened
                      async def close(self, uow, item_id: str, *, outcome: str) -> None   # emits WorkItemClosed
                      async def claim(self, uow, item_id: str) -> None   # v5 (I3, WFL-04): conditional UPDATE, see below
                      def queue(self, ctx) -> Select                     # open items of the actor JOIN visible_ids(ctx, type, "read")
class WorkCloseHook(TransitionHook): ...   # v5 (I3): cancels every open item for (ref, machine, edge.src), same UoW
class WorkItemOpened(DomainEvent): item_id; kind; ref; assignee    # v5 (I2): L7 notify subscribes
class WorkItemClosed(DomainEvent): item_id; kind; ref; outcome
class AssigneeGrant(GrantContributor): ...   # an open item grants read on its record to its assignee; an approval item
                                             # also grants `approve` on that record (pending owner decision §8 row 33)
# documents (5.3)
class Lockable(Capability):   capability = "lockable"; kwargs = ("locked_when", "editable_after_lock", "unlock_permission", "unlock_edge")
    # v5 (M6): locked_when = {machine: (state, …)}; a StateLock covering the record and its PART children (B3)
class Totals(Capability):     capability = "totals"; kwargs = ("sums", "quantize_at")   # v5 (I9): {"total": ("<part type>", "amount")}
class TotalsHook(SessionHook): rank = 25    # before_flush, before the rank-30 root bump
class Postable(Capability):   capability = "postable"; kwargs = ("poster", "post_action")
class Poster(Protocol):       async def entries(self, uow, doc) -> Sequence[Any]          # ENTRY rows
class Reversible(Capability): capability = "reversible"; kwargs = ("reverse_action",)
class Revisioned(Capability): capability = "revisioned"; kwargs = ("revision_field", "previous_field", "current_field")
@dataclass(frozen=True)
class FlowRule(Definition): source: str; target: str; kind: str; cardinality: Literal["1:1", "1:n", "n:1", "n:m"]; carries: Literal["none", "qty", "amount"] = "none"
class DocumentLink(Entity): source_type; source_id; target_type; target_id; kind; qty; amount; created_*; removed_at; removed_reason
class DocumentFlow:   async def link(self, uow, src: RecordRef, dst: RecordRef, kind: str, *, qty=None, amount=None) -> None
                      async def chain(self, uow, ref: RecordRef, *, depth: int = 3) -> FlowGraph   # access-filtered
                      async def open_amount(self, uow, src: RecordRef, kind: str) -> Decimal
                      # v5 (I9): source row FOR UPDATE, then every link counted under uow.integrity (a number, never rows)
class ExceptionQueue: async def raise_(self, uow, ref, code: str, params) -> None; async def clear(self, uow, ref, code) -> None
# approval (5.3)
@dataclass(frozen=True)
class ApprovalGate(Definition): key; record_type; machine; definition; approve_edge: str; reject_edge: str   # v5 (B1)
    when: Criteria | None = None; return_edge: str | None = None; recall_edge: str | None = None; system_bypass = False   # v10 (S7): defaults last
@dataclass(frozen=True)
class StepDef: seq; name_key; resolver: "ApproverResolver"; rule: Literal["any", "all"] = "any"   # v5: n-of-m deferred (pending owner decision §8 row 36)
    skip_if_same_holder = True; sod = ("not_initiator",); due_in: timedelta | None = None   # v10 (S7): defaults last
@dataclass(frozen=True)
class ApprovalDefinition(Definition): key: str; version: int; steps: tuple[StepDef, ...]
    resume_on_return: bool = False   # v5 (I6; pending owner decision §8 row 34)
class ApproverResolver(Protocol): async def holders(self, uow, record) -> set[str]   # user ids: role, unit head, field user, fixed
class UnitHead(ApproverResolver): def __init__(self, unit_field: str, *, role: str)   # v10 (S6): ACTIVE users holding `role`
    # (a Role key) with a current membership in the unit named by the record's `unit_field`
class ApprovalInstance(Entity): id; record_type; record_id; gate; round; definition_version; current_seq; snapshot; version
    status (open|approved|rejected|returned|recalled|voided)
    # v5 (I6): unique (record_type, record_id, gate) WHERE status = 'open'; round = the previous round of (record, gate) + 1
    # v5 (I8, I4): snapshot = when result, definition version, data-override versions (§8 row 9), record_version at open, holders per step
class ApprovalDecision(Record, AppendOnly, IntKey, Entity, Base, kind=RecordKind.LOG, read="platform.approval.read"): instance_id; round; seq
    actor_id; actor_kind; on_behalf_of; decision (approve|reject|return|recall|skip); comment; record_version; idempotency_key   # v10 (C9): no `at`
    # v5 (I1): unique (instance_id, round, seq, actor_id)
class Approvals:
    async def open_round(self, uow, entity, gate) -> ApprovalInstance | None    # called by the gate's TransitionHook; None when `when` is false
    async def decide(self, uow, ref, gate, decision, *, expected_version: int, comment: str | None = None,
                     idempotency_key: str | None = None) -> ApprovalInstance   # v5 (B1, B3, I1, M7)
    async def reresolve(self, uow, instance_id) -> None                         # v5 (I4): job handler, idempotent
class ApprovalGatePolicy(EdgePolicy): ...; class ApprovalHook(TransitionHook): ...; class ApprovalLock(StateLock): ...
```

**Gate and edges** (v5 B1). An `ApprovalGate` names four edges of one machine: `approve_edge` and `reject_edge` (required), `return_edge` and `recall_edge` (optional). `install()` checks that they exist and all leave the same src state (the gate's *pending state*). Every edge whose dst is the pending state opens a round through `ApprovalHook` when `when` holds; when `when` is false no round opens and the four edges are ordinary edges. While a round is open, `ApprovalGatePolicy` refuses any of the four edges with 409 `approval.pending` unless `via` is `EdgeAuthority("approval", <the open instance id>)`, so a holder of the approve key cannot bypass open steps with a direct `transition`. Only `Approvals.decide` fires these edges, and it calls `transition` as the deciding actor, so `on_behalf_of` reaches `TransitionLog` and SoD. `allowed()`, `actions_from_machine` and the Approval tab show the decide actions (`approval.approve`, `approval.reject`, `approval.return`, `approval.recall`), never the raw edges.

**Lock while pending** (v5 B3). `ApprovalLock` (a `StateLock`) locks the pending state of every gate; `Lockable` adds `locked_when`. `EditLockHook` (rank 20) refuses edits to a locked record and to its PartOf children, except `editable_after_lock` fields, so line amounts cannot change while approvers look at them or after approval. `decide()` takes the `expected_version` the approver saw and returns 409 `record.stale` if it differs. A locked state that is a gate's approve dst unlocks only through `Lockable.unlock_edge`, an edge back to a state before the pending state; `ApprovalHook` marks the decided instance `voided` on that edge, so the record must be submitted and approved again. `install()` refuses `unlock_permission` alone on such a state.

**Concurrency and retries** (I1). `transition` and `decide` take `expected_version` and an optional `idempotency_key`, and lock the record (`decide` then the instance) with `SELECT … FOR UPDATE` before any check runs. A repeated key returns the first result: `transition` finds its `TransitionLog` row, `decide` its `ApprovalDecision` row; the replay still runs `edge.permission` and `require(ref, read)` before returning the row (v10, C23), as the L6 replay re-runs `authorize` and `require` (§4.6). A decision that does not complete the gate writes the decision row and bumps the instance's own `version`, never the record's, so two parallel approvers under `rule="all"` do not give each other a false 409; the unique (instance_id, round, seq, actor_id) refuses a double decision by one person. The HTTP response replay is `IdempotencyRecord` (L6), which now ships with build step B6 (moved from build step B11) so edge actions are retry-safe from their first release.

**Work items** (I3). An item stores the (machine, state) it belongs to. `WorkCloseHook` cancels every open item for (ref, machine, edge.src) in the transition's UoW, and a rank-60 handler on the record's delete and deactivate events does the same, so an item cannot outlive its state; kinds without a state are declared `close="explicit"` and still close on delete and deactivate. A CHECK keeps exactly one assignee column set. `claim()` takes a role or unit item: `UPDATE … SET assignee_user = :me, assignee_role = NULL, assignee_unit = NULL, claimed_from = <old assignee>, claimed_at = now() WHERE id = :id AND status = 'open' AND assignee_user IS NULL AND <actor holds the role or is a member of the unit>`; zero rows → 409 `work.already_claimed`. `queue()` joins `visible_ids(ctx, record_type, "read")` per record type, so an item never sits in a queue while its record returns 404 (truth-table row 10).

**Approvers** (I4). When a step activates, its holders are `resolver.holders(record)` ∩ the users holding the approve edge's function key, minus SoD exclusions; they are stored in the instance snapshot, and one work item per holder (`assignee_user`, machine, pending state) is opened. At decide time the actor must be in both the stored holders and the holders resolved now, so a former holder cannot approve. A subscription on record events of `UserRole`, `RolePermission`, `Membership` and `User` status changes enqueues `approval.reresolve` jobs for affected open instances (dedupe key = instance id; idempotent): departed holders lose their items, new holders get items. An empty holder set, at activation or after re-resolution, opens one `approval.no_approver` item for holders of `platform.approval.admin`, who add a holder (audited) or return the record; a step is never auto-passed. Each holder's work item contributes `approve` on that record through `AssigneeGrant`, inside `K_glob` (pending owner decision §8 row 33).

**Skip and SoD** (I5). `skip_if_same_holder` skips a step only when a person who already approved an earlier step of the same round is a holder of it (for `rule="all"`, every holder); the skip is recorded as a `skip` decision with that person's id. A skip never applies to the initiator and never satisfies `not_initiator`. The initiator is the actor and `on_behalf_of` of the latest `TransitionLog` row of an edge into the pending state (falling back to the create row), so a re-submit by someone else changes it. `decide` accepts an actor who is a holder, or whose acting-for user is a holder through a `Delegation(scope="approvals")` whose `keys` include the approve edge's key; SoD compares both.

**Rounds** (I6; pending owner decision §8 row 34). Each opened round is a new `ApprovalInstance` row with `round` = previous + 1; the partial unique index allows one open round per (record, gate) and keeps the history. A return or recall closes the round (`returned`, `recalled`) and fires its edge. On the next submit the new round starts at step 1 when the record's version changed since the return; when it did not change, or when the definition sets `resume_on_return`, it resumes at the returning step and the earlier steps' approvals carry over by reference.

**Decide** (v5 B1, M7). In sequence: lock; idempotency (a replay still checks the approve edge's function key and `require(ref, read)`, v10 C23); version; holder and delegation check; function key and `require(ref, "approve")` (recall: `write`); step SoD; a comment is required for reject and return (422 `approval.comment_required`); recall only by the initiator and only before the round's first decision (409 `approval.recall_closed`). Then the decision row is written; a completed step closes its items and activates the next (skip rule applied); the last approval fires `approve_edge`, and reject, return and recall fire their edges at once, each through `transition(..., via=EdgeAuthority("approval", id))`.

**Numbering** (I7). (a) The counter key is (series, period, partition): the period comes from `reset` and the business date, the partition from the pattern's non-seq tokens (`{parent.number}`), and the value is taken with `INSERT … ON CONFLICT … DO UPDATE … RETURNING`. (b) NO_REUSE takes its number in its own short transaction on a separate connection, as `AuditSink` does: a rollback of the business UoW leaves a gap, never a reuse, and creates in one series do not queue on the counter row. GAPLESS takes the number in the posting UoW with the counter row `FOR UPDATE`; that UoW must stay short (no outbound calls, no bulk work). (c) `install()` refuses `reset="year"` without `{yyyy}` and `reset="month"` without `{yyyy}` and `{mm}`, so the unique index cannot collide when a period starts. (d) The period date is `Clock.today()` unless the series names a DATE `date_field` (pending owner decision §8 row 35). Counters are not Scoped; the uniqueness probe uses `uow.integrity`.

**Money conditions** (I8). A condition on a MONEY field takes a `Money` value and compiles to currency equality plus the amount comparison; `install()` refuses a bare number, or a MONEY field without `currency_field`, so 1000 in one currency never passes a threshold set in another. In a gate's `when`, a record whose currency matches no MONEY condition of the gate makes `when` true (fail closed: approval required). The instance snapshot pins the result of `when`, the definition version and the version of every data override in use (§8 row 9).

**Totals** (I9). `Totals` declares header fields summed from PART lines. `TotalsHook` (rank 25, `before_flush`) loads the root's parts, including pending inserts and deletes, recomputes each header field, quantizes it at `quantize_at`, and runs before the rank-30 root version bump. The fields are never client-writable (no `FormUse`; the DTO guard refuses them). A PART MONEY field takes the root's currency (install check). `DocumentFlow.link` and `open_amount` lock the source row `FOR UPDATE` and count every link under `uow.integrity`, so an actor who cannot see a downstream document cannot over-consume the open quantity (P2).

| Class | Responsibility | Invariants | PRD | P |
|---|---|---|---|---|
| `StateMachine`, `Edge`, `Stateful` | Lifecycle in code | Only declared edges; every edge has a permission key or explicit `UseWrite.WRITE`; terminal states have no outgoing edges; several machines per record allowed; status is written only by `transition` or the audited `import_status` (hook refuses direct writes and a non-initial create); a generated CHECK constraint limits each status column to the machine's states (DAT-06) | WFL-01, DAT-06 | P1 |
| `EdgePolicy`, `TransitionHook`, `StateLock`, `EdgeAuthority`, `EditLockHook` | Inversion points for higher L5 packages | Registered at `install()`; hooks run inside the transition's UoW before the post-image check; locks cover PART children | WFL-01, DAT-11 | P1 |
| `TransitionLog` | Immutable status timeline | One row per transition, same transaction, plus a create row; carries `record_version`, ack digests and the idempotency key (unique per actor) | WFL-03, AUD-03 | P1 |
| `SoD` | Separation of duties as a Check (moved from L4 in v4) | Evaluated on the server inside the transition; compares both `actor` and `on_behalf_of`; reads the latest occurrence of edge A | AUT-11, WFL-05 | P1 |
| `NumberSeries`, `NumberCounter`, `NumberService`, `Sequenced` | Business numbers | Unique index on the field. Counter key (series, period, partition). NO_REUSE: own short transaction, never reused. GAPLESS: only with `assign_on="post"`, counter `FOR UPDATE` in the posting transaction. `reset` requires its date tokens | DAT-04/06 | P1 |
| `WorkItem`, `WorkItems`, `AssigneeGrant`, `WorkItemOpened`, `WorkItemClosed` | Human work and queues | Exactly one assignee (CHECK); cancelled structurally when its (machine, state) is left or the record is deleted or deactivated; claim is a conditional UPDATE; the queue shows only readable records | WFL-04 | P1 |
| `Lockable` | No edits in the lock states | `locked_when` per machine; hook refuses non-allowlisted fields on the record and its PARTs; unlocking a gate-approved state is an edge that voids the approval; other unlocking is a permissioned, audited action | DAT-06, AUD-05 | P1 |
| `Totals` | Header totals from lines | Recomputed at rank 25 before the root bump; quantized at a named point; never client-writable | DAT-09 | P1 |
| `Postable`, `Poster` | Document → ENTRY rows | Post and entries in one transaction | DAT-03 | P2 |
| `Reversible`, `Revisioned` | Cancel after post; amend | Reversal writes opposite entries plus a link; exactly one current revision | DAT-03, AUD-09 | P2 |
| `FlowRule`, `DocumentLink`, `DocumentFlow` | Typed links, Related tab, open quantities | Only declared kinds; a link shows only if both ends are visible; removal is soft, with a reason; open amounts counted under `uow.integrity` with the source row locked | PRV-09 | P1 / P2 carried values |
| `ExceptionQueue` | "Needs attention" with reason codes | One open item per (record, code) | WFL-04 | P2 |
| `ApprovalGate`, `ApprovalDefinition`, `StepDef`, `ApproverResolver` | Approval as a policy on four edges of one src | Definitions versioned; an instance pins its version; gated edges fire only through `decide` (`approval.pending`); no self-approval by default; holders resolved at activation and re-checked at decide; no approver → admin item, never auto-pass; P1 scope per §8 row 36 (pending) | WFL-02/05, AUT-11 | P1 |
| `ApprovalInstance`, `ApprovalDecision`, `Approvals` | Approval runtime | One open round per (record, gate) (partial unique index), rounds kept; double decisions refused by unique (instance_id, round, seq, actor_id) and the instance version; record version checked at decide | WFL-02..05 | P1 |

**Error codes** (v10, C15). L4 and L5 codes that earlier versions named without a table, each with an `en` catalog entry. Statuses follow the error family (§4.0); where none was named before, v10 assigns one.

| Code | Status | When |
|---|---|---|
| `auth.csrf` | 403 | unsafe method without a valid CSRF token, or with a foreign `Origin` (§4.8) |
| `permission.denied` | 403 | function permission missing (access step 2) |
| `scope.action_denied` | 403 | the row is readable, the action is out of scope |
| `scope.write_out_of_scope` | 403 | post-image outside the write scope; the UoW rolls back |
| `record.not_found` | 404 | missing or concealed, identical bytes (§4.4) |
| `field.mask_token` | 422 | a write body carrying `_masked` (pending owner decision §8 row 61) |
| `field.read_only` | 403 | per-field write refused (P2) |
| `field.reveal_denied` | 403 | reveal without the field's reveal permission (also §4.8) |
| `access.escalation` | 403 | a grant of a key the grantor does not hold, a privileged key without `access.grant_privileged`, or a self-grant |
| `access.last_admin` | 409 | the change would leave no administrator |
| `access.system_output` | 403 | user-facing output requested as a SYSTEM actor |
| `org.unit_in_use` | 409 | deactivating a unit with active children, memberships or owned records without `move_to` |
| `owned.no_primary_unit` | 422 | create of an Owned record by an owner with no primary unit |
| `uow.too_many_events` | 422 | one UoW produced more than `max_events` events |
| `uow.event_loop` | 500 | more than `max_rounds` rounds, or a consumed list left unread (a programming error; correlation id only) |
| `workflow.initial_state` | 422 | a create with a non-initial status |
| `sod.same_actor` | 422 | BLOCK finding: separation of duties refused the edge |
| `approval.pending` | 409 | a gated edge fired outside `decide` while a round is open |
| `approval.comment_required` | 422 | reject or return without a comment |
| `approval.recall_closed` | 409 | recall after the round's first decision, or by someone other than the initiator |
| `work.already_claimed` | 409 | claim of an item someone else holds |
| `job.actor_inactive`, `job.not_permitted` | terminal job outcome | the job's actor is inactive or lost the permission (§4.3) |
| `client.actor_changed` | client only | `send` refused a write from a form bound to another actor (§4.9.3); the server never sends it |

### 4.6 L6 Application (6.1 `query` · 6.2 `services` · 6.3 `actions`)

v6 (B3): three ranks. `query` (6.1) is the read engine. `services` (6.2) holds `QueryService`, `CommandService` and `idempotency`, and may import query. `actions` (6.3) holds `Action`, the action runner, `ActionCatalog` and `actions_from_machine`, and may import both, so the runner reaches `Idempotency`, `Ack` and `CommandService` downward. `QueryService.meta()` describes fields, kind and capabilities only; the `/meta` action list is assembled at L8 (`http/meta`), which merges `ActionCatalog.meta(rt, ctx)` from 6.3. No L6 package imports a sibling.

```python
# ── query (6.1)
FilterRule = Condition                               # v6 (I2): the L1 Condition, compiled only through compile_criteria (L2)
@dataclass(frozen=True)
class SortKey: field: str; desc: bool = False       # v6 (I1): NULLS LAST in both directions; key_field appended as the tie-breaker
@dataclass(frozen=True)
class QuerySpec:
    q: str | None = None; filters: tuple[FilterRule, ...] = (); sort: tuple[SortKey, ...] = ()
    group_by: str | None = None; totals: tuple[str, ...] = ()
    page: int | None = None; size: int = 50; after: str | None = None   # v6 (I1): page and after are mutually exclusive
@dataclass(frozen=True)
class Page(Generic[T]):
    items: list[T]; total: int | None; total_capped: bool = False; next_after: str | None = None
    groups: list["GroupRow"] | None = None; totals: Mapping[str, str] = {}      # decimals as strings
    # v6 (I10): total exact up to count_cap, else total = count_cap and total_capped; None on keyset pages (pending owner decision §8 row 37)
class ListQuery(Generic[T]):                         # read adapter only, driven by FieldDefs
    record: ClassVar[type]; presets: ClassVar[Mapping[str, Criteria]] = {}; default_sort: ClassVar[tuple[SortKey, ...]] = ()
    loads: ClassVar[tuple[str, ...]] = ()            # v6 (I8): relationships loaded with selectinload; nothing else loads (lazy="raise")
    max_offset: ClassVar[int] = 10_000; count_cap: ClassVar[int] = 10_000; timeout: ClassVar[str] = "5s"
    max_filters: ClassVar[int] = 20; max_in: ClassVar[int] = 500; max_sort: ClassVar[int] = 3; max_q: ClassVar[int] = 200
    def base(self, uow) -> Select: ...               # override for joins; data filter still applies; no INNER JOIN to a Scoped table (I8)
    async def page(self, uow, spec: QuerySpec, *, action: Literal["read", "export"] = "read") -> Page[T]: ...   # v6 (I9)
    def queryable(self, ctx, use: Literal["search", "filter", "sort", "group", "total"]) -> frozenset[str]
        # v6 (B1): fields whose ListUse allows `use` AND FieldPolicy.may_query(ctx, rt, field)
# ── services (6.2)
class Service:  def __init__(self, uow: UnitOfWork);   # uses the caller's UoW; never commits; async def authorize(self, key: str) -> None
class RecordOut(BaseModel):                          # v6 (I3): base of every R
    allowed: Mapping[str, bool] = Field(default={}, alias="_allowed"); warnings: list[Finding] = []   # WARN findings of the command
    masked: list[str] = Field(default=[], alias="_masked")   # v10 (pending owner decision §8 row 61): masked fields; their values are null
class WriteDTO(BaseModel): model_config = ConfigDict(extra="forbid")   # v6 (B2): base of every C and U; unknown key → 422 field.unknown
class QueryService(Service, Generic[T, R]):
    record: ClassVar[type]; read_permission: ClassVar[str]; list_query: ClassVar[type[ListQuery]]
    loads: ClassVar[tuple[str, ...]] = ()            # v6 (I8): what get() loads, e.g. ("lines",)
    async def list(self, spec: QuerySpec) -> Page[R]; async def get(self, id: str) -> R
    async def meta(self) -> ResourceMeta             # fields with per-actor queryable flags, kind, capabilities; no actions (v6 B3)
    async def history(self, id: str, *, after: str | None = None, size: int = 50) -> Page[ChangeSetOut]   # v6 (M1): keyset paged
        # v10 (P12): a fixed keyset on (created_at desc, id), built with the History tab in build step B1; the generic
        # ListQuery keyset arrives in build step B11
class CommandService(QueryService[T, R], Generic[T, R, C, U]):
    write_permission: ClassVar[str]; checks: ClassVar[Sequence[Check]] = ()
    async def create(self, data: C, *, idempotency_key: str | None = None, ack: Ack | None = None) -> R
    async def update(self, id: str, data: U, *, version: int | None, ack: Ack | None = None,
                     idempotency_key: str | None = None) -> R   # v6 (B2): data.model_fields_set only; explicit null clears
    async def deactivate(self, id: str, *, version: int | None, reason: str, idempotency_key: str | None = None) -> R
    async def reactivate(self, id: str, *, version: int | None, reason: str, idempotency_key: str | None = None) -> R   # v6 (I11)
    async def delete(self, id: str, *, version: int | None, reason: str, idempotency_key: str | None = None) -> None   # kind rules decide
    # v6 (B2, I6): `version` is required whenever the record type is Versioned (422 record.version_required)
# Ack and bind_digest are declared in L2 next to Check (v5 M2, v6 I4) and re-exported here
class IdempotencyRecord(Entity):                     # v6 (I5); RetentionClass "platform.idempotency", 24 h (pending owner decision §8 row 41)
    key; actor_id; actor_kind; operation; target_id; request_hash; status_code; result_ref; outcomes (ids and codes only); created_at
    # unique (key, actor_kind, actor_id); inserted first, inside the business UoW; no response body and no field values are stored
class Idempotency:
    async def begin(self, uow, key: str, *, operation: str, path: str, target_id: str | None, body: bytes) -> "Replay | None"
    async def complete(self, uow, key: str, *, status_code: int, result_ref: RecordRef | None,
                       outcomes: Sequence["Outcome"] = ()) -> None
# ── actions (6.3)
@dataclass(frozen=True)
class Action:
    id: str; label_key: str; permission: str
    target: Literal["record", "bulk", "list"] = "record"   # v6 (M2): was `scope`; bulk = explicit ids, list = a QuerySpec ("select all matching")
    input: type[BaseModel] | None = None; requires_reason: bool = False
    confirm_code: str | None = None                  # v6 (M3): replaces confirm_key; raised as a CONFIRM finding, so API clients get the same 409
    applies: Criteria | None = None                  # v6 (I6): compiled into allowed_columns (`_allowed`) and re-checked in SQL at run
    run: "ActionRun"; bulk: Literal["atomic", "per_record"] = "per_record"   # atomic only when declared (pending owner decision §8 row 39)
    scope_action: str = "write"                      # v4 (I6): data-scope action required on each record; post-image checked after run
    long_running: bool = False                       # v6 (I7): runs as a job even for one record; 202 + job ref
    inline_max: int = 500                            # v6 (I7): above it the run is a job (pending owner decision §8 row 39)
class ActionRun(Protocol):                           # v6 (I6): typed; called once per record (per_record) or once for all (atomic)
    async def __call__(self, uow: UnitOfWork, entities: Sequence[Any], input: BaseModel | None, ack: Ack | None) -> None
@dataclass(frozen=True)
class Outcome: id: str; ok: bool; code: str | None = None; findings: tuple[Finding, ...] = ()   # v6 (I7): one per record
@dataclass(frozen=True)
class ActionRequest:                                 # v6 (I4, I6, I7)
    ids: tuple[str, ...] = (); versions: Mapping[str, int] = {}; spec: QuerySpec | None = None
    input: Mapping[str, Any] | None = None; acks: Mapping[str, Ack] = {}; reason: str | None = None; idempotency_key: str | None = None
class ActionRunner:  async def run(self, uow, rt: RecordType, action: Action, req: ActionRequest) -> "list[Outcome] | JobRef"
class ActionCatalog: def meta(self, rt: RecordType, ctx) -> list[ActionMeta]   # v6 (B3): merged into /meta at L8
def actions_from_machine(rt: RecordType, machine: StateMachine) -> list[Action]
    # v5 (B1, I1): a gated edge becomes its decide action (approval.approve/.reject/.return/.recall → Approvals.decide);
    # every edge action passes the client's expected_version and idempotency_key through
```

**Queryable fields** (v6 B1; §8 rows 31, 60). `page()` accepts a field for `q`, a filter, a sort key, `group_by` or `totals` only when it is in `queryable(ctx, use)`: its `ListUse` allows that use **and** `FieldPolicy.may_query` is true for the actor. A filter, sort, group or total on any other field is 422 `query.field_not_queryable` (one code whether the field is not listable or masked; `/meta` already tells the client which fields it may use). `q` names no field, so it searches only `queryable(ctx, "search")` and silently leaves masked fields out; `/meta` lists the fields `q` covers for this actor. Without the reveal permission, `q=<an email address>` therefore matches nothing through the email column and returns the same result as for an address nobody has, and no sum or group runs over a masked column. `install()` refuses a field of PERSONAL or higher in `default_sort`, in a preset, or in an action's `applies`, since those run for every actor. The keyset cursor holds only the values of the sort keys (all queryable, by the rule above) and the key.

**Paging** (I1). The key field is always appended as the last sort key, so equal values never swap between loads; every sort key is `NULLS LAST` in both directions. Keyset compiles to an expanded predicate (`col > :v OR (col = :v AND key > :k) OR col IS NULL`, and `col IS NULL AND key > :k` once the cursor is past the last value), not a row-value comparison, so NULLs neither stop nor repeat a page. `page` and `after` together → 422 `query.paging_conflict`. The cursor is opaque but not secret: it carries a hash of the canonical spec (record type, action, `q`, filters, sort); a mismatch or malformed cursor → 422 `query.cursor_invalid`. A forged cursor can only move bounds on fields the actor may query, under the same data filter, so it is not signed. Offset paging is capped at `page × size ≤ max_offset` (10 000); deeper requests → 422 `query.limit` and the client switches to keyset. Page size stays ≤ `PlatformConfig.list_max_page`.

**Filters and search** (I2, M4; pending owner decision §8 row 38). A `FilterRule` is the L1 `Condition`, so filters reuse `compile_criteria`: one compiler, its NULL semantics (§4.4), `Money` conditions and registered placeholders such as `{me}` and `{today}`. A date or date range on an `INSTANT` field compiles to business-zone days (§4.1 *Time model*); the UI states the zone. Operators are allowlisted per kind; anything else → 422 `query.op_not_allowed`:

| FieldKind | Operators |
|---|---|
| TEXT, EMAIL, PHONE, URL | `=`, `!=`, `in`, `not_in`, `empty` (substring match only through `q`) |
| LONGTEXT | `empty` (substring match only through `q`) |
| INT, DECIMAL, MONEY, QTY, PERCENT | `=`, `!=`, `<`, `<=`, `>`, `>=`, `between`, `empty`; MONEY takes a `Money` value |
| DATE, INSTANT, LOCAL_DATETIME, TIME | `=`, `<`, `<=`, `>`, `>=`, `between`, `empty` |
| BOOL | `=`, `empty` |
| ENUM, REF | `=`, `!=`, `in`, `not_in`, `empty` |
| TREE | `=`, `in`, `child_of`, `empty` |
| JSON, FILE | none |

`!=` and `not_in` exclude empty values (§4.4 *NULL semantics*); the filter UI labels them "is not (empty values excluded)" and offers `empty` as its own filter (M4). `q` is trimmed, at most `max_q` (200) characters, and has `%`, `_` and `\` escaped before `ILIKE … ESCAPE '\'`; `install()` refuses a `search=True` field without a trigram GIN index or a `Searchable` tsvector covering it. More than `max_filters` (20) filters, more than `max_in` (500) values in one `in`, or more than `max_sort` (3) sort keys → 422 `query.limit`. The list statement runs under `SET LOCAL statement_timeout = ListQuery.timeout` (default 5 s), restored afterwards; a timeout → 503 `query.timeout`.

**Counts** (I10; pending owner decision §8 row 37). `total` is `SELECT count(*) FROM (<filtered list query> LIMIT count_cap + 1)` under the same data filter: exact up to `count_cap` (10 000), above it `total = count_cap` with `total_capped = true` (shown as "10 000+"). Planner estimates (`pg_class.reltuples`, `EXPLAIN`) are never used, because they count hidden rows. Keyset pages return `total = None`. Group counts and totals run under the same data filter.

**Loading and joins** (I8). `ListQuery.loads` and `QueryService.loads` name the relationships loaded with `selectinload` (for example `get()` of a document with `("lines",)`); under `lazy="raise"` nothing else loads. REF labels come from one batched `IN` query per target type through the data filter, so a target the actor cannot read shows its id with no label. `install()` compiles each `base()` once and refuses an INNER JOIN to a Scoped table, which would silently drop parent rows the actor may see; outer joins get the data filter in the ON clause. `page()` adds the `_allowed` columns from `RecordAccess.allowed_columns` (record actions and each action's `applies`) and, for Stateful types, the batched `StateMachine.allowed`. v10 (P7): until build steps B5c and B6b, `_allowed` = `authorize` of the operation's key ∧ the trivial scope ∧ the `active` flag (`update` and `deactivate` on an active row, `reactivate` on an inactive one), and the `/meta` action list is empty.

**Write DTOs and PATCH** (v6 B2). Every C and U DTO derives from `WriteDTO` (`extra="forbid"`): an unknown key → 422 `field.unknown`. `update` applies only `data.model_fields_set`: an absent field is left alone, an explicit `null` clears a nullable field and is 422 `field.required` on a NOT NULL one. `version` travels beside the DTO (the PATCH body's `version`), never inside it, and is required when the record type is Versioned (422 `record.version_required`), so no Versioned write can skip the stale check. `install()` refuses any C or U DTO that declares a system-owned field: the type's `status_fields`, `Totals` fields, `number_field`, `version`, `Sourced` provenance columns, `Owned` columns (`owner_id`, `owner_name`, `owner_unit_id`; reassignment is an action), `Audited` columns, and the key field of a generated key. These were refused only at flush (rank 20) before; now the developer gets an install error and the client never reaches the opaque flush refusal.

**Command flow** (I3). `create`, `update`, `deactivate`, `reactivate`, `delete` and each record of an action run in this sequence; a test pins it:

1. Parse the DTO (`extra="forbid"`).
2. `authorize(key)` (access step 2).
3. Idempotency `begin` when a key is sent (*Idempotency* below); a replay returns here.
4. For an existing row: `require(ref, write | delete)` (404/403), then `SELECT … FOR UPDATE` and the version compare (409 `record.stale`).
5. Field policy: a body carrying `_masked` was already refused at L8 with 422 `field.mask_token` (v10; pending owner decision §8 row 61); per-field write (P2) → 403 `field.read_only`.
6. Apply only the fields set. v8 (I5, L6 touch): first, every REF or TREE value among them is checked with `may(read)` on its target as the actor (one batched query per target type); a missing or hidden target → 422 `field.ref_invalid`, the same bytes for both (§4.8).
7. Checks, all of them: any BLOCK → 422 with every BLOCK finding; otherwise any REASON or CONFIRM not covered by a bound ack → 409 `needs_decision`; WARN findings are kept.
8. Flush (ranks 10–50).
9. `check_post_image` (403 `scope.write_out_of_scope`).
10. Audit entry (with ack digests and reason) into `items["audit"]`; idempotency `complete`.
11. Return `R` with `warnings[]` holding the WARN findings. The UoW owner commits.

So a finding never answers an actor who may not write the record: checks run only after step 4.

**Acknowledgements** (I4). A REASON or CONFIRM finding is acknowledged by its **bound digest** `bind_digest(finding, target=…)` (L2), where the target is `<record type>:<id>@<version>` for a write to an existing row, an action or an edge, and `req:<request hash>` for a create. The 409 body lists each finding with its `ack` (§4.8 `FindingOut`). Because the target is part of the digest, an ack for a code-only finding (§4.4: out-of-scope findings carry no params, so their plain digest is constant) still covers one record at one version, and a stale ack makes the finding return. In bulk, acks and outcomes are per record (`ActionRequest.acks[id]`). BLOCK is never acknowledgeable.

**Idempotency** (I5; pending owner decision §8 row 41). Every write and every custom action takes an optional key. `Idempotency.begin` runs `INSERT … ON CONFLICT (key, actor_kind, actor_id) DO NOTHING RETURNING` as the first write of the business UoW, under a short `SET LOCAL lock_timeout`: a request with the same key still running holds the conflicting row, so the insert waits and then fails → 409 `idempotency.in_progress`. When the row already exists, a different `request_hash` → 409 `idempotency.key_reused`; the same hash is a replay. `request_hash` = sha256 over operation id, path, target id and canonical body (ack excluded). Because the row lives in the business transaction, a rolled-back or failed request leaves none: only successes are stored. A replay re-runs `authorize` and `require(result_ref, read)` and returns the original status with a fresh `get()` of `result_ref` (or the stored outcomes), so a revoked user cannot replay and masking is current. Rows expire after 24 h through `RetentionClass("platform.idempotency")` and its `RetentionTarget`; after that the key is new. `IdempotencyRecord` ships with build step B6; before that, a sent key → 422 `idempotency.unsupported`. v10 (P8): the canonical body and `request_hash` are built in the MVP, because a create's ack target `req:<request hash>` (*Acknowledgements*) needs them; only `IdempotencyRecord`, `Idempotency` and the header wait for build step B6.

| Operation | Dedupe truth | Response replay |
|---|---|---|
| `create` | `IdempotencyRecord` | `IdempotencyRecord` → fresh `get()`, original status |
| `update`, `deactivate`, `reactivate`, `delete` | the version (a blind retry gets 409 `record.stale`); optional key in `IdempotencyRecord` | `IdempotencyRecord` |
| edge action (`transition`) | `TransitionLog` unique key (§4.5) | `IdempotencyRecord` |
| `decide` | `ApprovalDecision` (§4.5) | `IdempotencyRecord` |
| custom action (record, bulk, list) | `IdempotencyRecord` with outcomes | `IdempotencyRecord` |
| action run as a job | `IdempotencyRecord` + `JobRequest.dedupe_key` = the key | 202 with the same job ref |
| inbound message | `Inbox` (§4.3) | – |

**Actions** (I6). A record action on a Versioned type takes the client's `expected_version` (`ActionRequest.versions[id]`); `deactivate`, `reactivate` and `delete` take `version`. `applies` is `Criteria`, compiled into `allowed_columns` for `_allowed` and re-checked in the same SQL at run; a row it no longer admits gets outcome `action.not_applicable`. Conditions that need code are `Check`s run inside the action. `run` is the typed `ActionRun(uow, entities, input, ack)`. Each record follows the *Command flow* with the action's `permission` at step 2 and `scope_action` at step 4. `confirm_code` raises a CONFIRM finding, so the UI dialog and an API client see the same 409 (M3).

**Bulk and select all** (I7; pending owner decisions §8 rows 39 and 40). `target="bulk"` takes explicit ids with their versions. `target="list"` takes a `QuerySpec` and re-runs it **as the actor at execution**: one statement selects the ids through `page()`'s compiler under the data filter for `scope_action` and the action's `applies`, never one `may()` per row; the UI shows the count re-checked at run time. Above `inline_max` (500) rows the run becomes a job (`JobRequest` `platform.action.run`, `run_as="initiator"`, actor re-resolved by `ActorResolver`) with commits per chunk of 100 rows and progress on its `JobRecord`; `long_running=True` sends even a single-record action there (202 + job ref). `per_record`: each row runs in its own savepoint with its own lock, version, ack, checks and post-image check; a failure rolls back that savepoint and records `Outcome(id, ok=False, code)`. `atomic`: inline only (above the cap → 422 `action.too_many`); the first BLOCK or refusal rolls everything back and the outcomes report why. Every changed row gets its own audit entry.

**Deactivate and reactivate** (I11). `reactivate` is the reverse of `deactivate` only: same permission, `require(ref, write)`, version, reason, audit and `RecordUpdated`; work items cancelled at deactivation stay cancelled; reactivating an active row → 409 `record.not_inactive`; deactivating an inactive row → 409 `record.not_active` (v10, P15). There is no generic undo: business effects are reversed through an L5 edge or `Reversible`.

**Export and import** (I9). `page(..., action="export")` passes `platform_scope_action="export"` to the data filter, so the exporter reads with export scope; field policy masks the output and the exporter runs as its initiator (§4.4). The `Importer` writes every row through `CommandService.create`/`update` in a savepoint per row (checks, field policy, post-image, per-row findings), never straight to the ORM; REASON and CONFIRM findings appear in the preview and the commit carries acks bound to each row's request hash.

**Saved views and layouts** (M5). A stored `QuerySpec` (saved views, build step B17) or table layout (user preferences, build step B16) is re-validated against the current FieldDefs and `queryable(ctx, …)` at load; a retired or no-longer-queryable field is dropped and reported as a `query.field_dropped` warning, never a failing list.

**Error codes** (M6). New L6 codes, each with an `en` catalog entry:

| Code | Status | When |
|---|---|---|
| `query.field_not_queryable` | 422 | filter, sort, group or total on a field not allowed by `ListUse` or not queryable by the actor |
| `query.op_not_allowed` | 422 | an operator outside the field kind's allowlist |
| `query.limit` | 422 | too many filters, `in` values or sort keys; `q` too long; offset beyond `max_offset` |
| `query.paging_conflict` | 422 | `page` and `after` both sent |
| `query.cursor_invalid` | 422 | malformed cursor or spec hash mismatch |
| `query.timeout` | 503 | the list statement hit its `statement_timeout` |
| `query.field_dropped` | warning | a saved view or layout lost a field at load |
| `field.unknown` | 422 | a key not declared by the write DTO |
| `field.required` | 422 | explicit `null` on a NOT NULL field |
| `field.ref_invalid` | 422 | a REF or TREE value whose target is missing or not readable by the actor (v8, L6 touch) |
| `record.version_required` | 422 | a write on a Versioned type without `version` |
| `record.stale` | 409 | version mismatch (also §4.5) |
| `record.not_inactive` | 409 | `reactivate` on an active row |
| `record.not_active` | 409 | `deactivate` on an inactive row (v10, P15) |
| `idempotency.key_reused` | 409 | same key, different request hash (also §4.5) |
| `idempotency.in_progress` | 409 | same key, request still running |
| `idempotency.unsupported` | 422 | a key sent before build step B6 |
| `action.not_applicable` | 422, or a per-record outcome | `applies` no longer admits the row |
| `action.too_many` | 422 | an `atomic` action over the inline cap |

| Class | Responsibility | Invariants | PRD | P |
|---|---|---|---|---|
| `QuerySpec`, `FilterRule`, `SortKey`, `Page`, `ListQuery` | Bounded, allowlisted list engine | Fields only from `queryable()` (ListUse ∧ `may_query`); per-kind operator allowlist through `compile_criteria`; key tie-breaker, NULLS LAST; `page` xor `after`; cursor bound to the spec hash; offset ≤ `max_offset`; exact count capped, never estimated; declared `loads`; no INNER JOIN to a Scoped table; statement timeout; page size ≤ config max | API-05/15/16, DAT-10, CRUD-02/09 | P0 (offset paging), P1 (keyset) |
| `Service`, `QueryService`, `RecordOut` | Reads, meta, paged history (export and import are served by `exchange` at L7, over the same `ListQuery` and FieldDefs) | Every method authorizes; the data filter is always on; `/meta` actions come from 6.3 | FND-04, API-01 | P0 |
| `CommandService`, `WriteDTO` | Writes with checks, versions, idempotency | Runs in the caller's UoW and never commits; the written command flow; `extra="forbid"`; only fields set apply, null clears; version mandatory for `Versioned`; no system-owned field in a write DTO (install); `reactivate` reverses `deactivate` | FND-04, DAT-11/12/14, API-02/14 | P0 |
| `Ack`, `bind_digest`, check protocol | Overridable findings | BLOCK cannot be acknowledged; an ack is bound to its finding and target (record at a version, or request hash), per record in bulk; an ack that no longer matches is ignored and the finding is returned again | API-03 | P0 |
| `Action`, `ActionRunner`, `ActionCatalog`, `Outcome`, `actions_from_machine` | Record, bulk and list commands; edges become actions | Versions on record actions; `applies` is SQL `Criteria`; `list` re-evaluated as the actor at run; inline cap, job above; per-record savepoints and outcomes; edge actions go through `transition`, gated edges through `Approvals.decide` (v5) | CRUD-06/08, DAT-14, WFL-01, JOB-05 | P1 |
| `IdempotencyRecord`, `Idempotency` | Retry-safe commands | Insert first in the business UoW; concurrent same key → 409 in progress; hash over operation, path, target and body; success only; replay re-authorizes; 24 h retention; ships with build step B6 since v5 (I1) | API-14, JOB-05 | P1 (the canonical body and `request_hash`: P0, v10 P8) |

### 4.7 L7 Platform services (7.1 `templates`, `files`, `search` · 7.2 `integration` · 7.3 `notify` · 7.4 `exchange`, `reports` · 7.5 `collaboration`)

v7 (I1): five ranks, so no L7 package imports a sibling. `templates` (7.1) renders text, HTML and PDF, print formats included, and imports no other L7 package; `files` (7.1) stores bytes; `search` (7.1) is a capability plus one query service. `integration` (7.2) holds connections, the one outbound HTTP client, signing and inbound webhooks. `notify` (7.3) imports templates, files and integration (its email channel is an adapter on a `Connection` behind `OutboundGate`). `exchange` and `reports` (7.4) import notify ("export ready", scheduled delivery), templates and files, and never each other. `collaboration` (7.5) reads every lower package for the timeline, mentions and followers. Rejected alternative: an L1 `NotificationRequest` handed over in `uow.items`, as `JobRequest` is; kept in reserve in case a package below 7.3 ever needs to notify.

**Output rule** (v7 B1). *Output for X is rendered as X.* Everything a person reads (email, in-app entry, PDF, export, scheduled report, search hit, timeline entry) is loaded and masked as that reader: the platform derives a context whose actor is the reader (`ActorResolver`), loads the data through `QueryService`/`ListQuery` under the data filter, and applies `FieldPolicy.mask` as that reader. A copy rendered for one person is never reused for another. The one exception is an external notification type (I8), whose fixed DTO is rendered as the initiator. Everything stored or queued on the way (outbox payloads, job payloads, `Delivery.params`, logs) holds `RecordRef`s and NORMAL primitives only; `install()` refuses a params model field or a template placeholder that maps to a PERSONAL-or-higher field (`notify.params_sensitive`).

```python
# ── templates (7.1)
@dataclass(frozen=True)
class TemplateDef(Definition):                     # v7 (M1): code-defined, packaged with the module; P1 source (pending owner decision §8 row 42)
    key: str; kind: Literal["email", "inapp", "print", "digest"]; data: type[BaseModel]   # data: the DTO the template may read
    sources: Mapping[str, "TemplateSource"]        # locale → subject, html and text sources
class Template(Record, IntKey, Audited, Versioned, Deactivatable, Base, kind=RecordKind.CONFIG,
               read="platform.templates.read", write="platform.templates.manage"):   # v7 (M1): P2 (LOC-07/08), a DB override of a TemplateDef
    key; locale; revision; subject; html; text; status (draft|active)   # unique (key, locale, revision); preview before activate
@dataclass(frozen=True)
class Rendered: template_key: str; revision: int; locale: str; subject: str | None; html: str | None; text: str | None; sha256: str   # v7 (M1)
class Renderer:                                    # v7 (B2, I15)
    def render(self, key: str, locale: Locale, data: BaseModel) -> Rendered   # data: a DTO of primitives; ORM objects refused
    def render_pdf(self, rendered: Rendered) -> bytes                        # url_fetcher: data: URLs and registered static assets only
    # Jinja ImmutableSandboxedEnvironment; loader = registered sources only (no file system; include/import/extends of registered names only)
    # globals and filters: format_instant, format_date, format_money, plural; no `safe`, no Markup; caps 2 s render time, 1 MiB output
@dataclass(frozen=True)
class PrintFormat(Definition):                     # v7 (I1): defined and rendered here; the print service is Printer (reports, 7.4)
    key: str; record_type: str; template: str; output: Literal["pdf", "html"]; permission: str   # v7 (I14): permission required
    pin: bool = True                               # v7 (I15): the rendered copy is kept as a FileObject
# ── files (7.1)
class FileObject(Entity):
    id; sha256; size; media_type (sniffed); declared_type; status (staged|quarantined|ready|rejected|deleted)
    owner_ref: PrincipalRef | None                 # v7 (I3): set on a file with no parent record (export, import report and error file, report output, print)
    retention: str                                 # v7 (I3, I4): RetentionClass key; owned outputs default to "platform.files.output"
    scanner; scanned_at; scan_result               # v7 (I5)
    source: RecordRef | None; source_version: int | None; template_revision: int | None   # v7 (I15): set on a pinned rendering
    created_by; created_at                         # bytes keyed by sha256 and shared; refcount = live Attachment rows + owner_ref (I4)
class StorageBackend(Protocol): async def put(self, key, stream); def open(self, key) -> AsyncIterator[bytes]; async def delete(self, key)
class Scanner(Protocol): name: str; async def scan(self, stream) -> Literal["clean", "infected", "error"]   # v7 (I5)
class Attachment(Entity): record_type; record_id; file_id; name; note; added_by; added_at; removed_at; removed_reason
class Attachable(Capability): capability = "attachable"; kwargs = ("max_bytes", "media_types", "change_permission")
class Files:                                       # v7 (B3, I3, I5)
    async def stage(self, uow, stream, *, name: str, allowed: frozenset[str], max_bytes: int,
                    owner_ref: PrincipalRef | None = None, retention: str | None = None) -> FileObject   # sniff, hash, put, scan job
    async def download(self, ctx, file_id: str, *, inline: bool = False) -> "Download"   # authorize, then stream with fixed headers
class Attachments: async def add(self, uow, ref, upload); async def list(self, uow, ref); async def open(self, uow, id); async def remove(self, uow, id, *, reason)
class FileStoreTarget(RetentionTarget): key = "platform.files"   # v7 (I4): the only code that deletes bytes
# ── search (7.1)
class Searchable(Capability): capability = "searchable"; kwargs = ("fields", "weight")
    # v7 (I9): a generated tsvector column on the record's own table; every field NORMAL (install check)
class GlobalSearch: async def search(self, ctx, q: str, *, types: Iterable[str] | None = None, limit: int = 20) -> list["SearchHit"]
    # v7 (I9): per type: feature switch, step-2 read key, then visible_ids; a hit carries ref and (masked) title only
# ── integration (7.2)
class Connection(Record, IntKey, Audited, Deactivatable, Base, kind=RecordKind.CONFIG,
                 read="platform.integration.read", write="platform.integration.manage"):   # v10 (C9)
    key; kind; enabled; can_read; can_write; secret_ref; secret_ref_next; key_id; base_url; allow_private: bool = False   # v7 (I12)
    timeout; max_response_bytes; service_identity_id                                  # v7 (I13): inbound calls run as this identity
    last_run_at; last_status; last_error_code; last_error                             # v7 (M5): last_error passes RedactionFilter, ≤ 1 KB
SecretRef = kernel.SecretRef                                               # v10 (C11): declared in L0 (§4.0), re-exported here
class Checkpoint(Entity): connection_key; stream; cursor; updated_at
class OutboundGate: def require(self, connection: Connection, operation: str) -> None   # writes off unless enabled
class OutboundHttp:                                 # v7 (I12): the only outbound HTTP client of the platform
    async def send(self, target: "Connection | WebhookSubscription", method: str, url: str, *,
                   body: bytes | None, headers: Mapping[str, str]) -> "HttpResult"
class Signer:                                       # v7 (I12)
    def sign(self, secret: SecretRef, key_id: str, body: bytes, *, ts: int) -> Mapping[str, str]   # Signature: t=<ts>,kid=<key id>,v1=<hex>
class WebhookIn: def verify(self, connection: Connection, raw: bytes, headers: Mapping[str, str]) -> None
    # signature over the raw bytes, timestamp, replay window; v7 (I13): constant-time compare, current and next secret accepted
class WebhookSubscription(Record, IntKey, Audited, Deactivatable, Base, kind=RecordKind.CONFIG,   # outbound, P2 (pending owner decision §8 row 48)
                          read="platform.integration.read", write="platform.integration.manage"):   # v10 (C9)
    url; events; secret_ref; secret_ref_next; key_id; allow_private; active; consecutive_failures; disabled_at; disabled_reason
class WebhookDelivery(Record, AppendOnly, IntKey, Entity, Base, kind=RecordKind.LOG, read="platform.integration.read",
                      retention="platform.integration"):   # v7 (I12): one row per attempt
    subscription_id; event_id; attempt; status_code; duration_ms; error_code
class WebhookSubscriptionDisabled(DomainEvent): subscription_id; reason   # v10 (C20): emitted at auto-disable; notify (7.3) subscribes
# ── notify (7.3)
@dataclass(frozen=True)
class NotificationType(Definition):
    key; category; channels: frozenset[Literal["email", "inapp"]]   # v7 (M6): the `work` channel is dropped
    template: str; recipients: "RecipientResolver"; mandatory = False
    on: type[DomainEvent] | None = None; when: Criteria | None = None   # v10 (S7): defaults last
    feature: str | None = None
    params: type[BaseModel] | None = None          # v7 (B1): RecordRef and NORMAL primitives only (install check)
    data: "DataLoader | None" = None               # v7 (B1): builds the template DTO as the recipient; default: get() of the ref
    max_recipients: int = 200                      # v7 (I7, NTF-06)
    external: bool = False                         # v7 (I8; pending owner decision §8 row 44)
    external_dto: type[BaseModel] | None = None; external_address: str | None = None; permission: str | None = None   # required when external
class DataLoader(Protocol): async def __call__(self, uow, ref: RecordRef, params: BaseModel | None) -> BaseModel   # runs in the recipient's context
class RecipientResolver(Protocol):   # v10 (C12): user ids for one emit; run by the fan-out handler, then Recipients.permitted per user
    async def __call__(self, uow, ref: RecordRef, params: BaseModel | None) -> set[str]
class Owner(RecipientResolver): ...  # v10 (S6): the record's owner_id (Owned)
class NotificationRule(Record, IntKey, Audited, Deactivatable, Base, kind=RecordKind.CONFIG,
                       read="platform.notify.read", write="platform.notify.manage"):   # v10 (C9)
    type_key; channel; recipients; active      # admin overrides of recipients/channels
class NotificationPreference(IntKey, Audited): user_id; type_key; channel; mode (immediate|digest|off)   # v7 (I7): unique triple; mandatory types ignore off
class Delivery(Record, AppendOnly, IntKey, Entity, Base, kind=RecordKind.LOG, read="platform.notify.read", retention="platform.notify",
               append_only={"mutable": ("decision", "decided_at", "provider_message_id", "error_code", "digest_id")}):   # v10 (S1): nested
    notification_id (id of the emit's outbox message); recipient_kind (user|external); recipient_id; recipient_address (PERSONAL, external only)
    channel; kind (send|digest); decision (pending|sent|pref_off|not_permitted|failed|digested|redirected|suppressed)
    template_key; template_revision; record_version; content_sha256; params (NORMAL only); provider_message_id; error_code; decided_at; digest_id
    # v7 (I7): unique (notification_id, recipient_kind, recipient_id, channel, kind)
class InAppNotification(Entity): user_id; type_key; ref; params; read_at; archived_at       # P2; params NORMAL only; text rendered as the reader at read time
class Recipients: async def permitted(self, uow, user_id: str, ref: RecordRef, *, feature: str | None = None) -> bool   # v7 (I2)
class Notifier: async def emit(self, uow, type_key: str, ref: RecordRef, params: BaseModel | None = None) -> None
    # v7 (I7): → one outbox row on "platform.notify.fanout" (ref, params, the emitter's actor snapshot); fan-out and sends below
class EmailChannel: async def send(self, delivery: Delivery, rendered: Rendered) -> str   # v7 (I6): environment guard; Message-ID from the delivery id
# ── exchange (7.4)
class ImportProfile(Definition): record_type; columns: tuple[str, ...]; key_columns; mode (insert|upsert)
                                 max_rows: int = 50_000; max_bytes: int = 20 * 2**20   # v7 (I11)
class ImportReport(Entity): id; profile; owner_ref; file_id; error_file_id; rows; findings; status; expires_at   # v7 (I11): owner only
class Importer: async def preview(self, uow, upload, profile) -> ImportReport; async def commit(self, uow, report_id, *, acks) -> JobRef
    # v6 (I9): every row written through CommandService in its own savepoint; never straight to the ORM
    # v7 (I11): commit is a job with single_flight = report_id
class Exporter: async def export(self, uow, record_type, spec, columns, fmt) -> FileResult | JobRef   # formula-safe cells; ListQuery.page(action="export") (v6, I9)
    # v7 (I10): one AuditLog row per export; row cap; the result is an owned file
# ── reports (7.4)
@dataclass(frozen=True)
class ReportDef(Definition): key: str; permission: str; params: type[BaseModel]; run: Callable; formats: tuple[str, ...]
                             small_cell_k: int | None = None      # v7: opt-in suppression (pending owner decision §8 row 46)
class ReportSchedule(Record, IntKey, Audited, Deactivatable, Base, kind=RecordKind.CONFIG,
                     read="platform.reports.read", write="platform.reports.schedule"):   # P2 (REP-07)
    report_key; params; recipients; schedule; owner_id     # v7: each copy evaluated as its recipient (pending owner decision §8 row 45)
@dataclass(frozen=True)
class MetricDef(Definition): key; permission; compute: Callable                 # dashboard tiles, computed on the server
                             scope: Literal["viewer", "global"] = "viewer"; global_permission: str | None = None   # v7 (I14)
class Printer: async def print(self, ctx, ref: RecordRef, format_key: str) -> "Download"   # v7 (I14, I15): authorize, render as the actor, pin
# ── collaboration (7.5)
class ActivityContributor(Protocol): async def entries(self, uow, ref: RecordRef) -> list[ActivityEntry]
class Commentable(Capability): ...   # P2: thread per record; comment (body, visibility, mentions as ids, soft delete with reason); history=True
class Followable(Capability): ...    # P2: followers; notifications by subscription
```

**Templates and rendering** (v7 B2, M1, I15; pending owner decision §8 row 42).

- *Source.* In P1 every template is a `TemplateDef` in a module manifest, reviewed and versioned with code; its revision is the module version plus a content hash. DB-editable `Template` rows with preview (LOC-07/08) are P2: a row overrides the `TemplateDef` with the same key and locale, starts as `draft`, is previewed against a sample DTO, and becomes `active` with a new `revision`. Editing needs `platform.templates.manage`, which is privileged; every save passes the same install-time checks.
- *Sandbox.* Jinja `ImmutableSandboxedEnvironment`. The loader serves only registered sources: no file system, and `include`, `import` and `extends` resolve only registered names. The `safe` filter and `Markup` do not exist in the environment, and a source naming them is refused (`template.unsafe`). Rendering is capped at 2 s and 1 MiB of output (`template.render_limit`).
- *Data.* `data` is a Pydantic DTO of primitives: strings, ints, bools, decimals as strings, dates and instants, and lists or nested DTOs of the same. The renderer refuses an ORM object, a callable, or a mapping of non-primitive values. Every placeholder in every source must exist on `TemplateDef.data` (install check).
- *Escaping.* Autoescape is on for the HTML part only. The text part is not escaped; CR and LF are stripped from the subject and from every header value. `href` and `src` values must be `http(s):` or `mailto:` (`data:` for images in a PDF); anything else becomes `#`.
- *PDF.* The PDF engine's `url_fetcher` allows `data:` URLs and the registered static assets of the platform and the module; every other URL (`file:`, any http address, internal addresses) fails the render.
- *Formatting* (I15). Templates format through four functions only: `format_instant(v)` (the recipient's `Locale.zone`, else the business zone; a naive datetime is refused), `format_date(v)` (a DATE is never converted through a zone), `format_money(v)` (`Money`: Decimal plus currency through Babel, the currency's minor units; a float is refused), and `plural(key, n)` (ICU). The locale is the recipient's, else `default_locale`.
- *Pinning* (I15). A sent or printed document must reproduce. Every `Delivery` records template key, revision, `record_version` and `content_sha256`. A `PrintFormat` with `pin=True` stores its rendered output as a `FileObject` carrying `source`, `source_version` and `template_revision`, owned by the reader it was rendered for (`owner_ref`), because of the output rule. A reprint by the same reader at the same record version and template revision returns the stored copy; another reader, a new record version or a new revision renders a new copy. The copy that went to an external recipient (I8) is owned by its initiator; others reach it only through `platform.notify.read` (admin, audited).

**Printing** (I14, I15). `GET /{rt}/{id}/print/{format}` calls `Printer.print`: `authorize(PrintFormat.permission)`, then `require(ref, "export")`, since a PDF leaves the platform and the export scope action implies read (§4.4); then the DTO is loaded as the actor, rendered, pinned and returned through `Files.download`. One AuditLog row `print` (ref, format, template revision, file id).

**Files** (v7 B3, I3, I4, I5; pending owner decision §8 row 43).

- *Upload.* `Files.stage` streams the upload under a byte cap (`Attachable.max_bytes`, else the platform cap; 413 `file.too_large`), computes the sha256, and sniffs the media type from the magic bytes. It refuses a sniffed type that disagrees with the declared type or the extension (422 `file.type_mismatch`) and a type outside `Attachable.media_types` (422 `file.type_not_allowed`). The default allowlist is raster images, PDF, plain text, CSV and office documents; HTML, SVG, XML and scripts only when a type lists them. The stored name is Unicode-normalized, stripped of control characters, CR, LF, quotes, `/` and `\`, and at most 200 characters.
- *Scan* (I5). A new file is `staged`. The `platform.files.scan` job runs the configured `Scanner` and moves it to `ready` (clean) or `quarantined` (infected); on a scanner error it stays `staged` and the job retries. Only `ready` files are served (409 `file.not_ready`). `PlatformConfig.storage.scanner` names the scanner; `scanner="none"` is accepted only when `environment != "prod"`, and in prod a missing scanner fails install (L0 touch: `storage.scanner`).
- *Download* (v7 B3; pending owner decision §8 row 43). Every download goes through `Files.download`, which authorizes (next item) and streams through the app with: `Content-Disposition: attachment`, unless the caller asks for inline and the sniffed type is in the inline allowlist (raster images other than SVG, PDF); the file name in RFC 6266 form with an RFC 5987 `filename*=UTF-8''…`, CR, LF, quotes, `/` and `\` stripped; `Content-Type` = the stored sniffed type; `X-Content-Type-Options: nosniff`; `Content-Security-Policy: sandbox`; `Cache-Control: private, no-store`. Presigned object-store URLs (at most 5 minutes, disposition fixed in the signature, private bucket) are option (b) of §8 row 43, for large files only.
- *Authorization* (I3). An attached file needs `may(read)` on its record (children follow the parent through `visible_ids`) and a live `Attachment`. An owned file (no parent record: export result, import report and error file, report output, pinned print) is served only to its `owner_ref`; anyone else gets 404 `record.not_found`, the same bytes as a missing file (v10, C24). Every download of an owned file writes one AuditLog row `file.download`. Owned files use `RetentionClass("platform.files.output")`, 7 days by default.
- *Lifecycle* (I4). Bytes are content-addressed by sha256 and shared; a file's refcount is its live `Attachment` rows plus its `owner_ref`. `put` runs before the UoW commits, so a rolled-back upload leaves bytes without a row, or a `staged` row without an attachment; nothing deletes bytes inline. `FileStoreTarget`, run by the retention job (§4.3), is the only path that deletes: it removes `FileObject` rows with refcount zero older than N hours (default 24) and owned files past their retention, skips anything under a legal hold (a hold on a ref covers its attachments, §4.3), deletes bytes no remaining row references, and deletes storage keys with no row older than N hours. Removing an attachment only sets `removed_at`. Erasure (§8 row 20) deletes bytes only at refcount zero.

**Search** (I9; P2).

- `Searchable.fields` must all be NORMAL; `install()` refuses PERSONAL or higher (`search.field_sensitive`), the same rule as `q` (§4.6 *Queryable fields*), because one shared tsvector cannot be masked per actor and `q=<an address>` would otherwise reveal that a row holds it. No `ts_headline` snippet is built from any field; a hit carries the ref and the title, masked as the actor.
- `GlobalSearch.search` applies, per type, the feature switch, the type's step-2 read key, and then `visible_ids`; a type that fails is skipped silently.
- The index is a `tsvector GENERATED ALWAYS AS (…) STORED` column on the record's own table, under GIN. It changes in the same transaction as the row, and a unit move needs no re-index because scope is resolved in SQL (§4.4 *Trees in scope*). An outbox-fed external index is P3 only.

**Integration** (I12, I13, M5; pending owner decisions §8 rows 47 and 48).

- *Outbound HTTP* (I12). `OutboundHttp` is the only client. It sends `https` only; it resolves the host and refuses (`integration.target_refused`) any loopback, link-local (cloud metadata addresses included), unspecified, multicast or private address, unless the target has `allow_private=True`, and even then never loopback, link-local or metadata addresses. It connects to the checked IP (Host header and SNI keep the name), so DNS rebinding cannot swap the target; redirects are off; connect and read timeouts apply; the response is capped at `max_response_bytes` (default 10 MiB). Example of `allow_private`: an internal system on a private network. Setting it needs `platform.integration.allow_private` (privileged), writes a SecurityEvent `integration_private_target`, and is listed in the install report. A URL is checked when saved and again at every send.
- *Signing* (I12). `Signer` adds `Signature: t=<unix seconds>,kid=<key id>,v1=<hex HMAC-SHA-256 of "<t>.<raw body>">`. Rotation uses two secrets: `secret_ref` signs; during an overlap `secret_ref_next` is also accepted inbound, then promoted. Timestamps outside ±5 minutes are refused.
- *Outbound webhooks* (P2; pending owner decisions §8 rows 47 and 48). Thin events `{event, type, id, version, occurred_at}`; the consumer fetches the record with its own API key, so its scope and masking apply. Each attempt writes a `WebhookDelivery` row under the outbox retry policy; after 20 consecutive failures spanning at least 24 h the subscription is disabled (`disabled_at`, `disabled_reason`) and a `WebhookSubscriptionDisabled` DomainEvent is emitted; notify (7.3) subscribes and tells the owner, so integration (7.2) never imports notify (v10, C20).
- *Inbound webhooks* (I13). `WebhookIn` routes belong to the signature-authenticated route class (§4.8 *Route classes*, install step 6b; v10 C14): sessionless and CSRF-exempt, the body capped (the inbox source cap) before it is read, the `Connection` named by the path, the signature compared in constant time against its current and next secret, the timestamp inside a replay window shorter than the inbox retention, then `Inbox.accept`. Processing runs as the connection's `ServiceIdentity` (its scopes), never SYSTEM; a connection that accepts webhooks without a service identity is refused at save.
- *Errors* (M5). `last_error` passes `RedactionFilter` and is cut to 1 KB; the stable code is in `last_error_code`.

**Notifications** (v7 B1, I2, I6, I7, I8, M6; pending owner decision §8 row 44).

- *Fan-out* (I7). `Notifier.emit` writes one outbox row on `platform.notify.fanout` holding ref, params and the emitter's actor snapshot; its id becomes the `notification_id`. The fan-out handler resolves recipients (`RecipientResolver`, then `NotificationRule`), keeps at most `max_recipients` (the rest get one `suppressed` Delivery each with `notify.recipient_cap`), and enqueues one outbox row per (recipient, channel) on `platform.notify.send` with `dedupe_key = <notification_id>:<recipient>:<channel>`.
- *Send* (v7 B1, I7). For each row: (1) insert the `Delivery` with `ON CONFLICT (notification_id, recipient_kind, recipient_id, channel, kind) DO NOTHING` in a short transaction; an existing row with a final decision ends the handler (a duplicate), an existing `pending` row (an earlier crash) continues with the same delivery id. (2) `Recipients.permitted`, else `not_permitted`. (3) Preference: `off` → `pref_off` (mandatory types ignore it); `digest` → `digested`. (4) Load the DTO with `data` in a context derived for the recipient, so masking is the recipient's, and render in the recipient's locale. (5) Send with `Message-ID: <delivery id>@<host>`, so a retry after a lost acknowledgement carries the same id; record `sent` or `failed` (retried under the outbox policy).
- *Recipients* (I2). `Recipients.permitted(user, ref)` = the user is ACTIVE ∧ the type's feature (and the feature the record type's read key requires) is enabled ∧ the user holds the record type's read key at step 2 ∧ `may(read, ref)` as the user. Notify (every channel and the digest) and collaboration (mentions, followers, the mention picker) both use it. It narrows the §4.4 *Scope outside the request path* rule, which names `may(read)` alone.
- *Environment guard* (I6). `EmailChannel` sends to a real recipient only when `PlatformConfig.environment == "prod"`. In dev and test, `mail.redirect_to` sends every message to one address (decision `redirected`, the original recipients listed in the first line of the text part) or `mail.allow_domains` lets through only addresses in those domains; anything else is `suppressed`, and with neither set nothing leaves. Unit tests cover a dev configuration holding real credentials (L0 touch: `PlatformConfig.mail` gains `redirect_to` and `allow_domains`).
- *Digest* (I7). `ScheduleDef("platform.notify.digest")` (daily, business zone) collects each user's `digested` Deliveries since the last digest, re-checks `Recipients.permitted` per entry, renders one `digest` template as the user, sends it with its own Delivery (`kind = digest`), and sets `digest_id` on the collected rows.
- *External recipients* (I8; pending owner decision §8 row 44). An `external=True` type sends to an address read from a declared EMAIL field of the record (`external_address`), not to a user, so `Recipients.permitted` cannot apply. Instead the emit needs the type's `permission` (checked as the initiator); the DTO is `external_dto`, a fixed model checked at install (each field and its sensitivity listed in the install report, no free text from params); it is rendered as the initiator, with the initiator's masking; each send writes one AuditLog row (type, ref, a hash of the address); `Delivery.recipient_address` is PERSONAL; the environment guard applies.
- *Channels* (M6). `email` and `inapp` only. The `work` channel is dropped: human work is a `WorkItem` opened by L5 `work` (WFL-04), with its own claim and close rules; a notification may announce it.
- `notify` contributes `RetentionClass("platform.notify")` for `Delivery`; integration contributes `platform.integration` for `WebhookDelivery`.

**Export and import** (I10, I11, M2).

- *Export* (I10). One AuditLog row per export: record type, spec hash, column list, row count, format, file id. Up to 5 000 rows inline; up to `max_export_rows` (default 100 000) as a job; above → 422 `export.too_large`. The result is an owned file (`owner_ref` = the initiator).
- *Formula safety* (M2). A text cell that starts with `=`, `+`, `-`, `@`, tab or CR, or a full-width variant of the first four, gets a leading `'`. Numeric, money and date cells are written as typed cells and stay numeric.
- *Import* (I11). Byte and row caps from the profile (422 `import.too_large`). XLSX through openpyxl in read-only mode and XML through `defusedxml` (no external entities, a bounded decompression ratio, else 422 `import.malformed`); CSV with a declared encoding and a field-size limit. The `ImportReport` holds raw rows, so it is owner-only and expires (`platform.files.output`); its error file (the original rows plus an error column, formula-safe) is an owned file. `commit` runs as a job with `single_flight = report_id` and refuses a committed report (409 `import.already_committed`), so a double commit is harmless. An upsert whose key matches a row the actor cannot see gives the code-only finding `import.key_conflict` (§4.4 *No leaks through findings*), never the row.

**Reports and metrics** (I14; pending owner decisions §8 rows 45 and 46).

- `ReportDef.run` executes through the session, so `DataFilter` applies as the viewer; group-by and sums use only fields in `queryable(ctx, …)` (§4.6 *Queryable fields*), else 422 `query.field_not_queryable`.
- `MetricDef.compute` runs under `DataFilter` as the viewer. A metric with `scope="global"` (an organization-wide figure) needs `global_permission`, runs inside `DataFilter.disabled(require=global_permission)` (audited), and is listed in the install report.
- *Scheduled reports* (P2; pending owner decision §8 row 45). The initiator owns the schedule and needs the report permission; at each run every recipient's copy is evaluated and rendered as that recipient, who must be ACTIVE and hold the report permission. This reads §4.4 *Scope outside the request path* ("scheduled reports run as their initiator") as: the initiator authorizes the schedule, each copy's content is the recipient's.
- *Small cells* (pending owner decision §8 row 46). Off by default; `ReportDef.small_cell_k` opts in: an aggregate over a PERSONAL dimension with fewer than k members shows as "< k".

**Collaboration** (M3; comments P2). A comment body is plain text or a sanitized Markdown subset (no raw HTML; links `http(s)`/`mailto` only); comments keep history (`history=True`); `visibility` is `all` (everyone who may read the record) or `internal` (holders of the type's write key). Mentions are user ids, and the mention picker lists only users for whom `Recipients.permitted(user, ref)` holds. Timeline `Delivery` entries are shown only to holders of `platform.notify.read`, since a `not_permitted` decision reveals another user's scope.

**Error codes** (v7). New L7 codes, each with an `en` catalog entry:

| Code | Status | When |
|---|---|---|
| `template.unsafe` | install | a source names `safe`, `Markup` or an unregistered template |
| `template.render_limit` | 422, or a failed Delivery | render time or output size over the cap |
| `notify.params_sensitive` | install | a params field or placeholder maps to a PERSONAL-or-higher field |
| `notify.recipient_cap` | Delivery code | recipients beyond `max_recipients` |
| `file.too_large` | 413 | upload over the byte cap |
| `file.type_mismatch` | 422 | sniffed type differs from the declared type or extension |
| `file.type_not_allowed` | 422 | sniffed type outside the allowlist |
| `file.not_ready` | 409 | download of a `staged` or `quarantined` file |
| `search.field_sensitive` | install | a `Searchable` field of PERSONAL or higher |
| `export.too_large` | 422 | more rows than `max_export_rows` |
| `import.too_large` | 422 | upload over the profile's byte or row cap |
| `import.malformed` | 422 | unreadable file, external entity or decompression ratio over the bound |
| `import.already_committed` | 409 | second commit of one report |
| `import.key_conflict` | per-row finding | upsert key matches a row the actor cannot see |
| `integration.target_refused` | 422 at save, failed attempt at send | address not allowed for the target |
| `integration.signature_invalid` | 401 | inbound signature, key id or timestamp check failed |

| Class | Responsibility | Invariants | PRD | P |
|---|---|---|---|---|
| `TemplateDef`, `Renderer`, `Rendered` | Localized templates defined in code | Sandboxed environment; registered-only loader; no `safe` filter or `Markup`; time and size caps; DTO-only data; HTML part escaped, subject and headers stripped of CR/LF; four formatting functions; revision recorded on each delivery | NTF-01..03, LOC-01 | P1 |
| `Template` | Admin-editable override with preview | draft → active with a new revision; privileged edit; same checks as install | LOC-07/08 | P2 (pending owner decision §8 row 42) |
| `FileObject`, `StorageBackend`, `Scanner`, `Attachment`, `Attachable`, `Attachments`, `Files`, `FileStoreTarget` | One file store, record links and owned outputs | Bytes stored once; sniffed type stored, mismatch refused; served only when `ready`, as an attachment with `nosniff` and CSP sandbox; attached files need `may(read)`, owned files their owner only; bytes deleted only by the retention target at refcount zero, never under a hold; a scanner is mandatory in prod | FIL-01..07 | P1 |
| `Searchable`, `GlobalSearch` | Global search | NORMAL fields only; no snippets; per type feature, read key and `visible_ids`; generated tsvector on the own table | REP-08 | P2 |
| `NotificationType`, `NotificationRule`, `NotificationPreference`, `Delivery`, `Recipients`, `Notifier`, `EmailChannel`, `InAppNotification` | Typed notifications | Output rule; params refs and NORMAL only; one outbox row and one Delivery per (recipient, channel) under a unique key; `Recipients.permitted` per recipient; no real send outside prod; mandatory types cannot be muted; external types only with a fixed DTO, audited | NTF-01..07 | P1 / P2 in-app |
| `ImportProfile`, `ImportReport`, `Importer`, `Exporter` | Data exchange | Dry run first; caps; safe parsers; reports and error files owner-only; single-flight commit; imports write through `CommandService`; exports read with the `export` scope action and field policy, are audited and formula-safe | REP-01..03, AUD-11 | P1 |
| `ReportDef`, `ReportSchedule`, `PrintFormat`, `Printer`, `MetricDef` | Reports, printed documents, dashboards | Run under `DataFilter` as the viewer; group and sum only queryable fields; global metrics only with their own permission; prints need the format permission and `export` scope, are rendered as the reader and pinned; no arbitrary SQL | REP-04..07 | P1 / P2 (schedules) |
| `Connection`, `SecretRef` (re-exported from L0), `Checkpoint`, `OutboundGate`, `OutboundHttp` | Integration registry and outbound calls | Secret values never stored or returned; writes off unless enabled; https only, resolved address checked and pinned, private targets only by audited opt-in, no redirects, response cap; `last_error` redacted | INT-01..03, INT-13, CFG-05, SEC-09 | P1 |
| `Signer`, `WebhookIn`, `WebhookSubscription`, `WebhookDelivery` | Signed webhooks | Inbound: signature-authenticated route, raw bytes verified in constant time, two-secret rotation, run as the connection's service identity; outbound: thin events, HMAC over `timestamp.body`, delivery log, auto-disable | INT-06/07 | P1 in / P2 out (a deliberate deviation: the PRD has INT-07 at P1; pending owner decision §8 row 48) |
| `ActivityContributor`, `Commentable`, `Followable` | Record timeline and discussion | The timeline is a read model merged from history, transitions, decisions, files and deliveries (deliveries for admins only); mentions and followers pass `Recipients.permitted` | NTF-04, WFL-03 | P1 timeline / P2 comments |

### 4.8 L8 HTTP and bootstrap (`http`, `*/api.py`, `bootstrap`)

v8 applies the L8 review. The section is written in the sequence a request meets it: routes, wire format, pipeline, owner, handlers, route classes, sign-in, transport, client address, limits, metadata caching; then `install()`, its refusal codes, production hardening, schema and readiness, processes, documentation and the CLI.

```python
class ProblemDetails(BaseModel):          # RFC 9457, media type application/problem+json
    type: str; title: str; status: int; detail: str | None; instance: str | None   # v8 (I4): type = "urn:problem-type:<code>"
    code: str; correlation_id: str; errors: list[FieldError] = []; findings: list[FindingOut] = []
class FieldError(BaseModel): loc: tuple[str | int, ...]; code: str; params: Mapping[str, Primitive] = {}   # never the input value
    # v8 (M4): a client-supplied key in `loc` is cut to 64 characters; at most 50 errors per response
class FindingOut(BaseModel): code: str; severity: Severity; params: Mapping[str, Primitive] = {}; field: str | None = None
                            ack: str | None = None   # v6 (I4): the bound digest to send back; None for BLOCK and WARN
RESERVED_BODY_KEYS = frozenset({"_acks", "_reason"})  # v8 (B1): taken out before the DTO parse, with "version" (§4.6 v6 B2)
# v10 (pending owner decision §8 row 61): a write body carrying "_masked" → 422 field.mask_token
IDEMPOTENCY_KEY = re.compile(r"[A-Za-z0-9_-]{1,128}")   # v8 (B1): the Idempotency-Key header
def record_router(rt: RecordType, service: type[QueryService], actions: Sequence[Action]) -> APIRouter   # routes in the table below
async def owned_uow(request: Request, endpoint: Callable[[UnitOfWork], Awaitable[Any]]) -> Response
    # v8 (I3): the UoW owner of a request: open → run → render the body → shielded COMMIT → respond; AuditSink.flush in finally
class ClientAddress: def of(self, request: Request) -> str   # v8 (I8): right-most untrusted X-Forwarded-For hop
def install(app: FastAPI, modules: Sequence[Module], config: PlatformConfig) -> Platform
class Catalog(CatalogView): registries: Mapping[str, Registry]; record_types: Registry[str, RecordType]   # one per install()
@dataclass(frozen=True)
class Platform: catalog: Catalog; uow_factory: UnitOfWorkFactory; report: InstallReport
class InstallError(Exception): phase: str; problems: tuple[str, ...]   # v8 (M2): each "<refusal code>: <where>"
```

**Route table** (I1, I2, M3; pending owner decisions §8 rows 49 and 50). Every route below sits under the prefix `/api/v1` (pending owner decision §8 row 49); a later incompatible version gets `/api/v2` beside it, and deprecation is announced with `Deprecation` and `Sunset` headers from a `RouteSpec.deprecated` flag when API keys (build step B15) give the API outside callers. `{rt}` is the record type key as one literal path segment (`crm.contact`); each record router is mounted per type, so `{rt}` is never a variable.

| Method and path | Operation | `operation_id` suffix |
|---|---|---|
| `GET /{rt}` | list | `list` |
| `POST /{rt}` | create (201, `Location`) | `create` |
| `GET /{rt}/-/meta` | meta: fields, kind, `zone_field`, actions, capabilities, allowed (§4.6 v6 B3: `QueryService.meta()` + `ActionCatalog.meta()`); v9 (I3, L8 touch): answered as the declared model `RecordTypeMetaOut` with `FieldMetaOut` entries, so OpenAPI exports its schema (§4.9.4) | `meta` |
| `GET /{rt}/-/export` · `POST /{rt}/-/import` | export, import (build step B14) | `export`, `import` |
| `POST /{rt}/-/actions/<action>` | one route per bulk or list `Action` | `action_<action>` |
| `GET /{rt}/{id}` | get (+ `_allowed`) | `get` |
| `PATCH /{rt}/{id}` | update | `update` |
| `POST /{rt}/{id}/deactivate` · `POST /{rt}/{id}/reactivate` | lifecycle (v6, I11) | `deactivate`, `reactivate` |
| `POST /{rt}/{id}/delete` | delete, only if the kind allows (pending owner decision §8 row 50) | `delete` |
| `POST /{rt}/{id}/reveal` | v9 (I4, L8 touch); v10: in the MVP (pending owner decision §8 row 61): body `{"field": name}`; runs `FieldPolicy.reveal` (`may(read)`, reveal permission else 403 `field.reveal_denied`, per-actor limit, one AuditLog row); answers `{"field", "value"}` with `no-store`; feature and read key of `rt.read` (§4.9.6) | `reveal` |
| `POST /{rt}/{id}/actions/<action>` | one route per record `Action`, edge actions included | `action_<action>` |
| `GET /{rt}/{id}/history` · `/transitions` · `/attachments` · `/related` · `/approval` · `/activity` · `/print/{format}` | capability `RouteSpec`s | from the `RouteSpec` |

- *Typed ids* (I1). `{id}` uses the converter of `RecordType.id_type`: `int` (digits), `uuid`, or `natural` (`[A-Za-z0-9_.~][A-Za-z0-9_.~-]{0,199}`, so never starting with `-`). A request whose id does not fit is 404 `route.not_found`. A natural-key create whose key does not fit the same pattern is 422 `field.invalid`.
- *Reserved segment* (I1). Collection-level routes sit under `-`, which no id can match, so a CONFIG row whose code is `meta` or `export` stays reachable and a collection action never meets a record path.
- *Duplicates* (I1). `install()` normalises every path template (parameter names dropped, converter types kept) across record routers, capability `RouteSpec`s, module routers and platform routers, and refuses a repeated (method, template) (`route.duplicate`), as well as a repeated operation ID (`route.operation_id_duplicate`).
- *One route per action* (I2). Each `Action` gets its own literal path, operation ID `<module>__<name>__action_<id>` and a body model built from `Action.input` (*Wire format*), so the generated SDK has a typed input per action. Every operation declares its Problem Details responses (401, 403, 404, 409, 422, 429, 503 as they apply) with the `application/problem+json` schema.
- *Operation IDs* (M3). `<module>__<name>__<verb>`, where `rt.key = "<module>.<name>"`; install refuses a module or record name that is not `[a-z][a-z0-9_]*` or that contains `__` (`module.name_invalid`), so two keys cannot produce one ID.

**Wire format** (v8 B1; pending owner decision §8 row 50). No `If-Match`: `version` is a body key, as the approved §4.6 v6 B2 rule says.

- *Bodies.* JSON objects only (`Content-Type: application/json`, else 415 `request.media_type`). The router reads the raw bytes once, under the size cap, and parses them with duplicate keys refused (422 `request.malformed`), so the bytes that are hashed and the object that is validated cannot differ.
- *Reserved keys.* `_acks` (bound digests, §4.6 *Acknowledgements*) and `_reason` are removed from the object before the DTO parse, together with `version`. They become `Ack(digests=frozenset(_acks), reason=_reason)` and the command's `version` and `reason` arguments; `_reason` is also the reason of deactivate, reactivate, delete and of a `requires_reason` action or edge. Any other key starting with `_` reaches the DTO and is 422 `field.unknown`. `install()` refuses a write DTO or `Action.input` field whose name starts with `_` (`dto.reserved_name`); `version` was already refused there as a system-owned field (§4.6). v10 (pending owner decision §8 row 61): a write body carrying `_masked`, the read-side list of masked fields, is a read body sent back and is refused with 422 `field.mask_token` before the DTO parse.
- *Shapes.* The OpenAPI body model of each operation is generated as the DTO (or `Action.input`) plus these keys, so the SDK types them.

| Operation | Body |
|---|---|
| create | `{<DTO fields>, "_acks"?: [digest, …], "_reason"?: text}` |
| update | `{"version": n, <fields set>, "_acks"?, "_reason"?}`; `version` required on Versioned types (§4.6) |
| deactivate, reactivate, delete | `{"version": n, "_reason": text, "_acks"?}` |
| record action | `{"version": n, "input"?: {<Action.input>}, "_acks"?, "_reason"?}` |
| bulk action | `{"ids": [id, …], "versions": {id: n}, "input"?, "_acks"?: {id: [digest, …]}, "_reason"?}` |
| list action | `{"spec": <QuerySpec>, "input"?, "_acks"?: {id: [digest, …]}, "_reason"?}` |

- *Idempotency key.* Header `Idempotency-Key`, 1–128 characters of `[A-Za-z0-9_-]`, else 422 `idempotency.key_invalid`; before build step B6 any key is 422 `idempotency.unsupported` (§4.6). v10 (P8): the canonical body below is built in the MVP for the create ack target. The router passes `Idempotency.begin` the operation ID, the path, the target id and the *canonical body*: the parsed object without `_acks`, serialized with sorted keys, no insignificant whitespace, UTF-8. That is L6's "canonical body, ack excluded"; a retry that only adds acknowledgements is the same request.
- *Delete.* `POST /{rt}/{id}/delete` with `{version, _reason}` (pending owner decision §8 row 50), because a `DELETE` body is dropped by some clients and proxies and a reason header would bypass the body rules above.
- *Responses.* create 201 with `R`; update, deactivate and reactivate 200 with `R`; delete 204; an action 200 with its `Outcome`s (a record action also returns the fresh `R`) or 202 with the job ref.

*Example: a Contact PATCH that meets the `UniqueEmail` CONFIRM check (§5.1).*

```http
PATCH /api/v1/crm.contact/42
Content-Type: application/json
X-CSRF-Token: <value of the __Host-csrf cookie>

{"version": 7, "email": "a.lee@example.org"}
```

```http
HTTP/1.1 409 Conflict
Content-Type: application/problem+json
Cache-Control: no-store
X-Correlation-ID: 01JF3K9Q7N2V

{"type": "urn:problem-type:needs_decision", "title": "Confirmation needed", "status": 409, "detail": null,
 "instance": "/api/v1/crm.contact/42", "code": "needs_decision", "correlation_id": "01JF3K9Q7N2V", "errors": [],
 "findings": [{"code": "crm.contact.email_in_use", "severity": "confirm", "params": {}, "field": "email",
               "ack": "9c1e…"}]}
```

`ack` is `bind_digest(finding, target="crm.contact:42@7")` (§4.6). The finding carries its code only, because the duplicate may sit in a unit the actor cannot read (§4.4). It still tells the actor that the address they typed is in use; that disclosure is accepted and documented (pending owner decision §8 row 67). `FindingsDialog` shows it; on confirm the client sends the same change with the acknowledgement:

```http
PATCH /api/v1/crm.contact/42
Content-Type: application/json
X-CSRF-Token: <value of the __Host-csrf cookie>

{"version": 7, "email": "a.lee@example.org", "_acks": ["9c1e…"]}
```

```http
HTTP/1.1 200 OK
Content-Type: application/json
Cache-Control: no-store

{"id": 42, "version": 8, "name": "A. Lee", "email": null, …, "_allowed": {"update": true, "deactivate": true},
 "_masked": ["email"], "warnings": []}
```

The `email` value in the response is masked for every reader; a holder of its reveal permission uses Reveal (§4.9.6). On the wire it is `null` and listed in `_masked` (pending owner decision §8 row 61). An ack sent with version 6, or for record 43, does not match and the 409 comes back. From build step B6 the client may add `Idempotency-Key`; both requests then hash the same canonical body, since `_acks` is excluded.

**Request pipeline** (I3, I4, I13, M4). Every `/api` request passes these steps in this sequence, and a test pins it. L6's own sequence (parse the DTO, then `authorize`, §4.6 *Command flow*) is unchanged inside step 8.

1. Transport (install step 6a): body cap on `Content-Length` and on the streamed body (413 `request.too_large`), request timeout, response security headers.
2. Context: correlation id validated or replaced and echoed as `X-Correlation-ID` on every response (M4); client address (I8); locale.
3. Route match with typed converters; no route → 404 `route.not_found`, wrong method → 405 `route.method_not_allowed` with `Allow`, both as Problem Details.
4. Route class (*Route classes*): public → the `ANONYMOUS` actor; signature-authenticated → `WebhookIn` (§4.7); authenticated → `Principal.resolve` (401 `auth.required`), and on unsafe methods the `Origin` check and `Csrf.verify` (403 `auth.csrf`). Security limits are counted inside the steps that write the counted rows (*Limits and timeouts*).
5. Feature switch (I13; access stack step 1): the route's feature is the `requires_feature` of the `PermissionDef` its permission names (record routes: `rt.read`, `rt.write`, `rt.delete`; actions: `Action.permission`; edges: `Edge.permission`, `UseWrite.WRITE` read as `rt.write`; capability and module routes: `RouteSpec.permission`). Disabled → 404 `feature.disabled`, before the body is read and before `authorize`, so a switched-off feature writes no `denied` row.
6. Body (*Wire format*): raw bytes read once, JSON parsed without duplicate keys, `version`, `_acks` and `_reason` taken out, `Idempotency-Key` validated.
7. The UoW owner (`owned_uow`) opens the UoW and sets `AuditSink.current()`.
8. The service runs: a write follows §4.6 *Command flow* steps 1–11 (1 parse the DTO, 2 `authorize`, 3 idempotency `begin` with the canonical body, … 11 build `R`); a read runs `authorize`, the query under the data filter and masking.
9. The owner renders the response body, commits in a shielded scope, and responds (*Unit of work owner*).
10. Any exception: rollback, then the handler table (*Exception handlers*). Every response carries `X-Correlation-ID` and the headers of step 6a.

**Unit of work owner** (I3). The owner is an explicit wrapper (`owned_uow`) that the router puts around each endpoint body, not the exit code of a `yield` dependency, whose timing relative to the response depends on the framework version. It opens the UoW, runs the handler, then renders the response body to bytes, so a serialization error still rolls back. Next it commits inside `anyio.CancelScope(shield=True)`: a client disconnect or the request timeout cannot cancel a commit half way (API-16). Only then is the prepared response sent. A failure at `COMMIT` (a deferred constraint, a serialization failure) rolls back and becomes a Problem response, so a client never receives a 2xx for a write that did not commit (NFR-10). A cancellation that arrives before the commit starts rolls back. `AuditSink.flush()` runs in `finally`, inside the same shielded scope, after commit or rollback (§4.3). Database work before the commit is bounded by `statement_timeout`, not by cancelling the task.

**Exception handlers** (I4, I5). Every error response is Problem Details. `type` is `urn:problem-type:<code>`: stable across hosts, environments and API versions, and listed with its `en` text in the generated error catalogue. `title` comes from the message catalog in the request locale; `detail` is null unless the code's catalog entry builds one from allowlisted params; `instance` is the request path without its query.

| Source | Status | `code` | Notes |
|---|---|---|---|
| no route | 404 | `route.not_found` | Starlette's own 404 replaced |
| wrong method | 405 | `route.method_not_allowed` | `Allow` header |
| no or invalid session or API key | 401 | `auth.required` | no detail; the SPA starts sign-in |
| body over the cap | 413 | `request.too_large` (uploads `file.too_large`) | |
| wrong content type | 415 | `request.media_type` | |
| malformed JSON, duplicate keys | 422 | `request.malformed` | no input echoed |
| `RequestValidationError` | 422 | `request.invalid` | `errors[]`: `FieldError`s with `field.unknown`, `field.required`, `field.invalid`, never the input |
| `BusinessError` | 422 | its code | BLOCK findings in `findings[]` |
| `NotFound` | 404 | its code, e.g. `record.not_found` | missing and concealed give identical bytes (§4.4) |
| `PermissionDenied` | 403 | its code | `denied` AuditLog row (§4.4) |
| `Conflict` | 409 | its code, e.g. `record.stale`, `idempotency.key_reused` | |
| `NeedsDecision` | 409 | `needs_decision` | each `FindingOut` with its `ack` |
| any other `PlatformError` | its `status` | its code | params allowlisted |
| `IntegrityError`, unique | 409 | the `ConstraintCodes` code | |
| `IntegrityError`, check or not-null | 422 | the `ConstraintCodes` code | |
| `IntegrityError`, foreign key on insert or update | 422 | `field.ref_invalid` | same bytes as the L6 pre-check (I5) |
| `IntegrityError`, foreign key on delete | 409 | `record.in_use` | |
| `IntegrityError`, unmapped name | 500 | `internal` | correlation id only |
| `QueryCanceled` (statement timeout) | 503 | `query.timeout` | `Retry-After` |
| deadlock, serialization failure, lock timeout outside idempotency | 409 | `request.retry` | safe to retry with the same `Idempotency-Key` |
| request timeout | 503 | `request.timeout` | |
| rate limit | 429 | `rate.limited` | `Retry-After` |
| anything else | 500 | `internal` | correlation id only; the stack goes to the redacted log |

*Reference targets* (I5; L6 touch in §4.6 *Command flow* step 6). Before the set fields are applied, every REF or TREE value in them is checked with `may(read)` on its target as the actor, one batched query per target type. A missing and a hidden target give the same 422: one `FieldError` at that field with code `field.ref_invalid` and no params. A foreign-key violation that races the check maps to the same bytes, so the response never tells whether a hidden id exists.

**Route classes** (I6, M5).

| Class | Routes | Actor | CSRF |
|---|---|---|---|
| public | `GET /health/live`, `GET /health/ready`, `GET /auth/login`, `GET /auth/invite/{token}` (v10, pending owner decision §8 row 62), `GET /auth/callback`, `POST /auth/logout` | `ANONYMOUS` (logout: the session's user when the cookie is valid) | logout only |
| signature-authenticated (v7) | `POST /hooks/{connection}` (§4.7) | the connection's `ServiceIdentity`, never SYSTEM | exempt |
| authenticated | every other route under `/api/v1`, and `/openapi.json` in prod | session user or API-key service | every unsafe method |
| internal | `/metrics` | none; separate listener | – |

- `ActorKind.ANONYMOUS` (L0 touch) has no id and no roles; `EffectivePermissions` is empty and the scope is `none`. A public route that reached a service by mistake is therefore denied, never widened as it would be under SYSTEM, whose scope is `all`. Audit and security rows of public calls (a failed login) carry `actor_kind = anonymous`.
- A route missing from these lists and lacking authentication fails install (`route.unclassified`).
- Webhooks (M5): an unknown or inactive `Connection` in the path and a bad signature give the same 401 `integration.signature_invalid`; an unknown connection is compared against a dummy secret, so timing does not separate the two either.
- `/metrics` (OPS-07/08) is served only on the internal listener `PlatformConfig.http.metrics_bind` (unset: no metrics endpoint). The reverse proxy never routes to it.

**Sign-in routes** (I6; IAM-02, IAM-08).

- `GET /auth/login?return_to=<path>` starts the OIDC code flow with PKCE, `state` and `nonce`. `return_to` must be a relative path: one leading `/`, not `//` or `/\`, no scheme, no CR, LF or other control character, at most 2 000 characters after normalization; anything else is replaced by `/`. It is stored with the PKCE verifier and the nonce in a server-side login state (10 minutes, named by the `__Host-login` cookie) and never read from the callback's query string, so the callback cannot be turned into an open redirect.
- `GET /auth/callback` checks `state` against that login state, exchanges the code, verifies the ID token (issuer, audience, nonce, expiry), maps (issuer, subject) through `ExternalIdentity`, opens the session (`Sessions.open`, new id) and redirects to the stored `return_to`. Any failure → 401 `auth.login_failed` and a `login_failed` SecurityEvent, which the per-address limit counts.
- `GET /auth/invite/{token}` (v10, P5; pending owner decision §8 row 62): checks the one-time invite, stores its hash in the login state and starts the flow above; the callback binds (issuer, subject) to the invited user (§4.4 *Invitations*). A bad, used or expired token → 401 `auth.login_failed`.
- `POST /auth/logout`: with a valid session it requires the CSRF header, revokes the session (`Sessions.logout`) and clears the session and CSRF cookies; with no valid session it only clears cookies. Both answer 204 with `Clear-Site-Data: "cache"`. `GET /auth/logout` → 405.

**Transport** (v8 B3; install step 6a; SEC-04, SEC-07).

- *Cookies.* Session: `__Host-session` with `Secure; HttpOnly; SameSite=Lax; Path=/`, no `Domain`, lifetime at most the absolute session expiry. CSRF: `__Host-csrf` with `Secure; SameSite=Strict; Path=/`, readable by the SPA, which echoes it in `X-CSRF-Token`; the server compares its hash with `UserSession.csrf_hash` (§4.4 `Csrf`). Login state: `__Host-login` with `Secure; HttpOnly; SameSite=Lax`, 10 minutes. Browsers accept `Secure` cookies on `http://localhost`, so dev needs no exception.
- *CORS.* None for the BFF: the SPA and `/api` share one origin and no `Access-Control-*` header is sent. `allowed_origins` (L0) has two uses: on unsafe methods the `Origin` header (or, when absent, `Referer`) must equal the origin of `base_url` or an entry of `allowed_origins`, else 403 `auth.csrf`; and it is the exact CORS allowlist for a browser origin that calls with an API key, never with credentials. `*` is refused in every environment (`config.origin_wildcard`).
- *Caching.* Every `/api` response carries `Cache-Control: no-store`, except `/meta` and `/app-config` (*Metadata caching*); file downloads carry `private, no-store` from `Files.download` (§4.7).
- *Headers on every response.* `X-Content-Type-Options: nosniff`; `Referrer-Policy: no-referrer`; on `/api` responses also `Content-Security-Policy: default-src 'none'; frame-ancestors 'none'`.
- *SPA.* `index.html` is served with `Content-Security-Policy: default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data: blob:; connect-src 'self'; object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'` and `Cache-Control: no-cache`; content-hashed assets are `public, max-age=31536000, immutable`. The platform's static handler sets them, or the reference proxy configuration when the proxy serves the SPA; a test fetches `index.html` and checks the headers.
- *HSTS* (SEC-07, P1). In prod every response carries `Strict-Transport-Security: max-age=31536000; includeSubDomains`.

**Client address** (I8). `PlatformConfig.trusted_proxies` (L0 touch) lists the networks of the reverse proxies. When the TCP peer is inside them, `ClientAddress` walks `X-Forwarded-For` from the right and takes the first address that is not inside them, and `X-Forwarded-Proto` and `X-Forwarded-Host` are read. When the peer is not trusted, the peer address is the client and every forwarded header is ignored. The ASGI server's own proxy-header handling is off, so there is one implementation. This address is the only one written to `SecurityEvent.ip` and `UserSession.ip` and the only one the limits count. A catch-all network (`0.0.0.0/0`, `::/0`) is refused (`config.trusted_proxy_invalid`).

**Limits and timeouts** (I7; pending owner decision §8 row 51). Defaults come from `PlatformConfig.http` (L0 touch).

| Limit | Default | Over it |
|---|---|---|
| JSON body | 1 MiB (`max_json_bytes`), on `Content-Length` and while streaming | 413 `request.too_large` |
| upload | `Attachable.max_bytes` or the import profile's cap, else `max_upload_bytes` (50 MiB); one file part; other form fields ≤ 8 KiB | 413 `file.too_large` or `request.too_large` |
| handler time | 30 s (`request_timeout`); the commit section is shielded | 503 `request.timeout` |
| statement | `SET LOCAL statement_timeout = '15s'` in every request UoW; `ListQuery.timeout` (5 s) overrides for lists | 503 `query.timeout` |
| idle transaction | `SET LOCAL idle_in_transaction_session_timeout = '30s'` | 503 `request.timeout` |
| lock wait | `SET LOCAL lock_timeout = '5s'`; idempotency sets its own shorter one (§4.6) | 409 `request.retry` |
| request headers | the ASGI server's limit (16 KiB) | refused by the server |

- *Uploads.* A route that accepts a file reads `request.stream()` with a streaming multipart parser and hands the file part to `Files.stage` as a stream under its cap. FastAPI `UploadFile` and `Form` are not used, because they spool the whole body to disk before any cap applies.
- *Jobs* use `JobDef.timeout` (§4.3), not these values.
- *Generic rates* (pending owner decision §8 row 51). Per-address and per-API-key-prefix request rates are enforced by the reverse proxy before the app. With several web processes an in-process counter sees only its share, so the app keeps none. The reference proxy configuration returns the same Problem body for 429.
- *Security limits* (pending owner decision §8 row 51; SEC-08). They are counted in PostgreSQL over the evidence rows these events already write, so every process sees one count and nothing new is stored: `login_failed` per client address (10 in 10 minutes, then `/auth/login` and `/auth/callback` answer 429 for that address); `api_key_invalid` per key prefix and per address (10 per minute, §4.4); reveal per actor (30 per hour, counted over `reveal` AuditLog rows, §4.4 *Field policy*). Indexes on `SecurityEvent (kind, ip, created_at)` and `(kind, (safe_meta->>'prefix'), created_at)` and on `AuditLog (action, actor_id, created_at)` serve these counts (L3 touch: indexes only).
- Over a limit → 429 `rate.limited` with `Retry-After` = the seconds until the oldest counted row leaves the window.

**Metadata caching** (I12). `/meta` and `/app-config` depend on the actor. They carry `Cache-Control: private, no-cache` and an `ETag` = sha256 of (catalog hash of this build, settings version, the actor's kind and id, the actor's permission-set hash, the actor's preferences version, locale, enabled features); a matching `If-None-Match` → 304 with no body. v9 (B3, L8 touch): the actor id and the preferences version (0 until `UserPreference` ships in build step B16; bumped on every preference write) are in the tag, so a second user with the same permissions, locale and features, or the same user after a zone change, never receives a 304 for another profile; the SPA also fetches `/app-config` with `cache: "no-store"` on first load and after an actor change (§4.9.3). `/meta` of a type whose read key the actor lacks → 404 `route.not_found`, the same bytes as an unknown type; of a type whose feature is off → 404 `feature.disabled`. `/app-config` lists only the record types the actor may read and the navigation items it may use. Logout sends `Clear-Site-Data: "cache"`, and the SPA clears its query cache on logout and on a 401 (§4.9.2, §4.9.3).

**`install()` steps** (v8 B2, I1, I11, I13, M2, M6). Problems are collected per phase into `InstallError(phase, problems)`, each problem written as `"<refusal code>: <where>"`. Phase 1 stops at once on a missing dependency or a cycle, because every later phase needs the module sequence; every other phase reports all its problems before it fails (M2).

1. Sort modules by `depends_on`; a missing dependency or a cycle fails (`module.dependency_missing`, `module.dependency_cycle`).
2. Create a new `Catalog` and collect each listed record class's `__record_spec__` and every definition into its registries; nothing is read from module globals, so a test can call `install()` twice with its own `MetaData`.
3. Validate (v8, B2). For every record type, each capability's `Capability.validate(rt, catalog)`; for every definition, `Definition.validate(catalog)` (L1 touch); then the checks that span the whole catalog and so belong to L8: kind rules, module names and key prefixes, permission keys, FieldDefs against columns, polymorphic tables, write DTOs, `ConstraintCodes` coverage. The v7 list stays in force: kind rules, `Capability.requires`/`kinds`, permission keys, FieldDefs vs columns, indexed access fields, registered polymorphic tables, series patterns (v5: `reset` needs its date tokens, `date_field` is a DATE), gates on real edges (v5: the four gate edges leave one src; `unlock_edge` on gate-approved lock states), every `Edge` with a permission or explicit `UseWrite.WRITE`, terminal states without outgoing edges, MONEY conditions with a `Money` value, `Totals` sums over the type's own PARTs, flows between real types, importable job handlers, unique operation IDs, PART roots `Versioned`, placeholder keys registered, IANA zones (config, schedules), no naive timestamp outside `LOCAL_DATETIME`, NUMERIC for exact kinds, a `ConstraintCodes` entry for every named unique/check constraint, and the L6 refusals (v6, §4.6). v8 adds the refusals that L1–L7 assign to `install()` but v7 left out of this step (searchable and notification fields NORMAL, template placeholders and `safe`/`Markup`, aggregates over Scoped tables, the prod scanner, MONEY `currency_field`, reveal permissions, key prefixes, inbox retention). The *Install refusal codes* table below is the complete list.
4. Freeze registries.
5. Build the `UnitOfWorkFactory` from all capability hooks, sorted by rank.
6. Middleware. (6a) Transport (v8, B3): body cap and request timeout, cookies, the `Origin` check, cache and security headers, HSTS in prod; the configuration checks of *Production hardening* run here. (6b) Context and correlation (inbound id validated, else replaced; echoed in `X-Correlation-ID`), client address, authentication as one global dependency with the route classes above, session and CSRF (§4.4), audit, security limits. v7 (I13, L8 touch): the signature-authenticated class for inbound webhooks (§4.7) is listed explicitly like the public routes, sessionless and CSRF-exempt, the body capped (the inbox source cap) before it is read, verified by `WebhookIn` with a constant-time compare against the secret of the `Connection` the path names, and processed as that connection's `ServiceIdentity`, never SYSTEM. A route missing from every class list and lacking authentication fails install.
7. Problem Details exception handlers: the full table above, Starlette's 404 and 405 and the 401 included, plus the `RequestValidationError` override.
8. Mount, under `/api/v1` (pending owner decision §8 row 49): a record router per record type with a service, one route per `Action`, capability `RouteSpec`s, module routers, platform admin routers (users, roles, settings, audit, jobs, integrations), `/app-config`, `/health/live`, `/health/ready`, the sign-in routes, and `/openapi.json` and `/docs` per *API documentation*. v8: ids use typed converters, collection routes the `-` segment (I1); each route's feature is derived from its permission, and a `requires_feature` naming no `FeatureDef` fails (I13); a duplicate (method, normalised template) or operation ID fails (I1).
9. Write the install report: what each record type received; v8 (M6) also the replaced services (§8 row 14), global metrics, external notification DTO fields with their sensitivity, `UseWrite.WRITE` edges, `allow_private` targets, the route table with each route's class, permission and feature, and the production-hardening result; secrets masked.

**Install refusal codes** (v8 B2). Every code is a constant in `bootstrap/refusals.py`, with an `en` catalog entry. A test (`tests/install/test_refusals.py`) asserts that each code has a fixture under `tests/install/refusals/` whose `install()` fails with exactly that code, and that no validator returns a code missing from this table. v10 (P14): the test covers the codes of the installed packages only; each package lists its codes, and a code's fixture is added in the build step that introduces its validator (so `gate.*`, `series.*`, `template.*`, `notify.*`, `files.*` and `metric.*` arrive with their steps). Codes given to refusals that earlier versions described without a code are names only; each refusal keeps its meaning.

| Code | Refused when | Checked by |
|---|---|---|
| `config.environment_missing` | `environment` unset (L0 touch: no default) | `PlatformConfig` |
| `config.zone_invalid` | `business_zone`, a `ScheduleDef.zone` or another configured zone is not a valid IANA key (§4.1) | `PlatformConfig`, `ScheduleDef.validate` |
| `config.origin_wildcard` | `*` in `allowed_origins` | step 6a |
| `config.trusted_proxy_invalid` | a `trusted_proxies` entry that is not a network, or a catch-all network | step 6a |
| `config.prod_debug` | prod with FastAPI `debug=True` | step 6a |
| `config.prod_insecure_base_url` | prod with a `base_url` that is not `https` | step 6a |
| `config.prod_api_key_pepper_missing` | prod, `ApiKey` installed, no pepper `SecretRef` | step 6a |
| `config.prod_dev_issuer` | prod with an OIDC issuer that is not `https`, is a loopback or private host, or is marked as a development or mock issuer | step 6a |
| `config.prod_embedded_workers` | prod with the worker or scheduler embedded in `web` (pending owner decision §8 row 52) | step 6a |
| `module.dependency_missing`, `module.dependency_cycle` | a `depends_on` names no listed module, or the graph has a cycle | step 1 |
| `module.name_invalid` | a module or record name not `[a-z][a-z0-9_]*`, or containing `__` | step 3 (L8) |
| `module.key_prefix` | a key a module contributes does not start with `<module>.` (§4.1 `Module`) | step 3 (L8) |
| `registry.duplicate` | two entries with one key in a registry (§4.0 `Registry`) | step 2 |
| `record.kind_rule` | a kind table rule broken (§4.1 *Kind rules*) | step 3 (L8) |
| `record.permission_unknown` | a permission key on a record type, edge, action, route, nav item or definition names no `PermissionDef` | step 3 (L8) |
| `capability.requires_missing`, `capability.kind_not_allowed` | `Capability.requires` or `kinds` not met | step 3 (L8) |
| `field.column_mismatch` | a FieldDef with no column or `expr`, or a kind that contradicts its column | step 3 (L8) |
| `field.dto_not_subset` | a DTO field that is not a FieldDef | step 3 (L8) |
| `field.access_not_indexed` | `access=True` on an unindexed column | step 3 (L8) |
| `field.reveal_permission_missing` | a field of PERSONAL or higher whose `FieldDef.reveal` is unset (§4.1 `FieldDef`; v10 C13) | step 3 (L8) |
| `field.money_currency_missing` | a MONEY field without `currency_field` (§4.1, §4.5 I8) | step 3 (L8) |
| `field.zone_field_missing` | a TIME or LOCAL_DATETIME field without `zone_field` (§4.1 *Time model*) | step 3 (L8) |
| `field.naive_timestamp` | a naive `TIMESTAMP` column whose FieldDef is not LOCAL_DATETIME | step 3 (L8) |
| `field.exact_not_numeric` | a float column for DECIMAL, MONEY, QTY or PERCENT | step 3 (L8) |
| `criteria.field_not_allowed` | a condition on an undeclared or non-access field, more than one relation hop, or over the size bound | `Criteria` check in step 3 |
| `criteria.placeholder_unknown` | a placeholder key with no `PlaceholderDef` | step 3 |
| `criteria.money_bare_number` | a condition on a MONEY field with a bare number (§4.5 I8) | step 3 |
| `ref.polymorphic_unregistered` | a table with a `record_type` column that is not a registered polymorphic child | step 3 (L8) |
| `part.root_not_versioned` | a PART whose root is not `Versioned` | `PartOf` |
| `constraint.code_missing` | a named unique or check constraint with no `ConstraintCodes` entry | step 3 (L8) |
| `scoped.column_not_indexed`, `scoped.access_field_unknown`, `scoped.on_part` | a Scoped mapping to an unindexed column or an unknown access field, or a PART declared Scoped | `Scoped.validate` |
| `scope.aggregate_over_scoped` | a `FieldDef.expr` or `column_property` aggregate that reads a Scoped table (§4.4 *Statement coverage*) | step 3 (L8) |
| `retention.class_unknown` | a `retention` key naming no `RetentionClass` | step 3 (L8) |
| `job.handler_unimportable` | a job, topic or schedule handler that cannot be imported | `JobDef.validate`, `OutboxTopic.validate` |
| `inbox.retention_too_short` | `platform.inbox` retention not longer than the `WebhookIn` replay window (§4.3, INT-14) | `RetentionClass.validate` |
| `feature.unknown` | a `requires_feature`, `NotificationType.feature` or `NavItem.feature` naming no `FeatureDef` | `PermissionDef.validate`, step 8 |
| `series.reset_token_missing`, `series.date_field_not_date`, `series.gapless_not_post` | `reset` without its date tokens; a `date_field` that is not DATE; GAPLESS without `assign_on="post"` (§4.5) | `NumberSeries.validate` |
| `edge.permission_missing` | an `Edge` with neither a permission key nor `UseWrite.WRITE` | `Stateful.validate` |
| `machine.terminal_has_edges` | a terminal state with an outgoing edge | `Stateful.validate` |
| `gate.edge_missing`, `gate.src_mismatch`, `gate.unlock_permission_only` | a gate edge that does not exist; gate edges with different src states; `unlock_permission` alone on a gate-approved lock state (§4.5) | `ApprovalGate.validate` |
| `totals.not_own_part`, `totals.part_currency` | a `Totals` sum over a type that is not this record's PART; a PART MONEY field not in the root's currency | `Totals.validate` |
| `flow.type_unknown` | a `FlowRule` between unregistered types | `FlowRule.validate` |
| `query.sensitive_default` | a PERSONAL-or-higher field in `default_sort`, a preset or an action's `applies` (§4.6) | step 3 (L8) |
| `query.inner_join_scoped` | an INNER JOIN to a Scoped table in `ListQuery.base()` | step 3 (L8) |
| `query.search_not_indexed` | a `search=True` field without a trigram GIN index or a covering `Searchable` tsvector | step 3 (L8) |
| `query.loads_unknown` | a `loads` entry that is not a relationship | step 3 (L8) |
| `dto.not_write_dto`, `dto.system_field` | a C or U DTO not derived from `WriteDTO`, or declaring a system-owned field (§4.6) | step 3 (L8) |
| `dto.reserved_name` | a write DTO or `Action.input` field starting with `_` (v8) | step 3 (L8) |
| `template.unsafe` | a template source naming `safe`, `Markup` or an unregistered template (§4.7) | `TemplateDef.validate` |
| `template.placeholder_unknown` | a placeholder not on `TemplateDef.data` (§4.7) | `TemplateDef.validate` |
| `notify.params_sensitive` | a params field or template placeholder that maps to a PERSONAL-or-higher field (§4.7) | `NotificationType.validate` |
| `notify.external_incomplete` | `external=True` without `external_dto`, `external_address` (an EMAIL field) or `permission` (§4.7) | `NotificationType.validate` |
| `search.field_sensitive` | a `Searchable` field of PERSONAL or higher (§4.7) | `Searchable.validate` |
| `files.scanner_missing` | prod with `storage.scanner` unset or `"none"` (§4.7) | step 6a |
| `metric.global_permission_missing` | `MetricDef(scope="global")` without `global_permission` (§4.7) | `MetricDef.validate` |
| `route.unclassified` | a route in no route class and without authentication | step 6b |
| `route.duplicate`, `route.operation_id_duplicate` | a repeated (method, normalised path template), or a repeated operation ID | step 8 |

**Production hardening** (I11). `environment` is required with no default (L0 touch). When it is `prod`, step 6a refuses debug mode, a non-`https` `base_url`, a missing API-key pepper once `ApiKey` is installed, a development or mock OIDC issuer, embedded workers, and a missing scanner (§4.7). In every environment it refuses `*` in `allowed_origins` and a catch-all trusted proxy. The codes are in the table above. Mail outside prod is held back at send time by the environment guard (§4.7), not refused at install.

**Schema and readiness** (I9). Install checks the `MetaData`, not the database, so the database is checked in two other places.

- *Fresh-database check* (CLI `migrate --check`, run in CI). On an empty PostgreSQL: `alembic upgrade head`; then `alembic check` (autogenerate against the application `MetaData`) must report no difference, which catches a migration that omits a table, column, index, GIN index or unique constraint; then the readiness checks below; then a downgrade of the newest revision and an upgrade again. Autogenerate does not compare partial-index predicates, triggers or partitions, so the readiness checks cover them.
- `/health/live`: the process runs; no database access.
- `/health/ready`: 200 only when the database answers within 1 s; `alembic_version` equals the head of this build; the evidence triggers exist on the evidence tables that are installed (`AuditLog` and `SecurityEvent` in the MVP, `ChangeSet` from build step B1; §4.3; v10 C7, P4); the partitions of those tables exist for the current and next month (`migrate` creates N months ahead, §4.3); every partial unique index of the `MetaData` exists with its predicate (`pg_indexes`); and the process is not draining. Otherwise 503 with the names of the failing checks only (OPS-02).

**Processes and lifecycle** (I10; pending owner decision §8 row 52; FND-10).

- *Processes.* `web`: the ASGI app, any number of instances. `worker` (CLI `worker [--queues …]`): job claims per `QueueDef`, the outbox worker, inbox processing. `scheduler` (CLI `scheduler`): schedule ticks; a second instance is harmless because of the unique `(schedule_key, scheduled_for)`, but one is the norm. Embedding the worker and scheduler in `web` is a dev-only opt-in (`--embedded-workers`), refused in prod. The MVP runs `web` only; `worker` arrives with build step B2 and `scheduler` with build step B3.
- *Deployment sequence.* `migrate` → `seed` (seed contributors and permission sync) → start `web`, `worker` and `scheduler`. `web` never migrates at startup; until the database is at head it reports not ready.
- *Lifespan.* Startup: `install()`, the engine, then ready. Shutdown on SIGTERM: mark draining (`/health/ready` → 503); stop accepting connections; wait for in-flight requests up to the grace period (30 s); drain the `spawn` tasks; in `worker`, `JobWorker.shutdown(grace)` (§4.3); flush pending `AuditSink` entries; `engine.dispose()`.

**API documentation** (I6; pending owner decision §8 row 53; API-12). Dev and test serve `/docs` (Swagger UI) and `/openapi.json`. Prod serves no Swagger UI; `/openapi.json` is an authenticated route that needs `platform.api.docs` (privileged, held by the system administrator role). `export-openapi` writes the same document without a database (API-07/08).

**CLI:** `migrate` (Alembic; `--check` runs the fresh-database check; v10 (P4): `--partitions` creates the evidence partitions N months ahead), `seed` (idempotent seed contributors + permission sync), `create-admin --issuer … --subject …` (bootstrap the first administrator, idempotent, audited; IAM-10), `export-openapi` (deterministic, no database), `export-messages` (v9), `report`, and from build steps B2/B3 `worker` and `scheduler`. v9 (L8 touch, §8 row 54): `export-messages` writes the `MessageCatalog` per locale as content-hashed files for the SPA (deterministic, no database). **`GET /app-config`** returns user (v9: with actor kind and id), effective permissions, enabled features, locale and zone (v9, I6, L8 touch: the user's zone and `business_zone` both, the `preferences_version`, and the currency registry as code → minor units), modules, filtered navigation, public settings, and per readable record type its label, kind and allowed operations; never secrets (API-10). The CSRF token travels in its cookie, not here, so the response stays cacheable per actor.

**Error codes** (v8). New L8 codes, each with an `en` catalog entry (install refusal codes are in their own table above):

| Code | Status | When |
|---|---|---|
| `route.not_found` | 404 | no route, an id that does not fit its converter, or `/meta` of a type the actor may not read |
| `route.method_not_allowed` | 405 | the path exists for another method |
| `auth.required` | 401 | no, expired or invalid session or API key |
| `auth.login_failed` | 401 | the OIDC callback failed a check |
| `request.malformed` | 422 | not valid JSON, or a duplicate key |
| `request.invalid` | 422 | the body or query failed schema validation; details in `errors[]` |
| `request.media_type` | 415 | a body that is not `application/json` (or multipart on an upload route) |
| `request.too_large` | 413 | body over the cap |
| `request.timeout` | 503 | handler time or idle transaction over its limit |
| `request.retry` | 409 | deadlock, serialization failure or lock timeout; retry with the same key |
| `rate.limited` | 429 | a security limit or the proxy rate; `Retry-After` set |
| `idempotency.key_invalid` | 422 | an `Idempotency-Key` outside `[A-Za-z0-9_-]{1,128}` |
| `record.in_use` | 409 | delete of a row another row still references |
| `field.reveal_denied` | 403 | v9 (I4): reveal of a field whose reveal permission the actor lacks |
| `field.invalid` | 422 | a value of the right type outside its allowed form, e.g. a natural key that does not fit the converter |
| `internal` | 500 | anything unmapped; correlation id only |

| Class | Responsibility | PRD | P |
|---|---|---|---|
| `ProblemDetails` + handlers | One error contract with a correlation ID; no stack traces, input values or driver text; the full handler table; `urn:problem-type:` types | API-04, SEC-05 | P0 |
| `record_router`, wire format | Predictable routes with typed ids, the `-` segment, one route per action, stable operation IDs; reserved body keys, `Idempotency-Key` header | API-01/02/06, API-14 | P0 (header from build step B6) |
| Request pipeline, `owned_uow` | The fixed request sequence; commit before the response, shielded from cancellation | API-16, NFR-10 | P0 |
| Transport, `ClientAddress`, limits | Cookies, CORS, cache and security headers, HSTS; trusted proxies; body caps, timeouts, security rate limits | SEC-04/07/08 | P0 (HSTS P1) |
| `install`, `Catalog`, `Platform`, `InstallReport`, `InstallError`, refusal codes | Deterministic startup that fails clearly; every refusal has a code and a failing fixture; production hardening | FND-01/02, FND-10 | P0 |
| `/app-config`, `/meta`, health | Client bootstrap and record metadata, cached per actor by ETag; readiness checks the database at head | API-10, OPS-02 | P0 |
| Sign-in routes, route classes | OIDC start and callback with a safe `return_to`; the one-time invite route (v10, pending §8 row 62); POST logout; `ANONYMOUS` actor; internal metrics | IAM-02/08, API-12 | P0 |
| Processes, lifespan | `web`, `worker`, `scheduler`; drain on shutdown; migrate → seed → start | FND-10, OPS-02 | P0 (`web`), P1 (`worker`, `scheduler`) |
| OpenAPI export, CLI | Contract drift caught in CI; fresh-database check | API-07/08, DEV-02 | P0 |

### 4.9 L9 UI (React + TypeScript)

v9 applies the L9 review. L4–L8 hand the client a set of duties (§1 rule 6, §4.4 *Field policy*, §4.6 *Queryable fields*, *Paging*, *Bulk*, §4.8 *Transport*, *Metadata caching*); this section writes each one down, so no page builds them ad hoc. The server stays the gate: every rule below keeps the client from undoing a guarantee L4–L8 give, and none of them replaces a server check. The section follows the path of a page: ranks and routing (4.9.1), the transport (4.9.2), session and actor (4.9.3), metadata and the record client (4.9.4), write rules (4.9.5), reveal (4.9.6), lists (4.9.7), time, money and numbers (4.9.8), errors by code (4.9.9), browser security (4.9.10), language and accessibility (4.9.11), the type gate (4.9.12), the P1 client contracts (4.9.13), tests (4.9.14), pages and components (4.9.15).

```ts
// 9.1 ui: tokens.css + primitives (shadcn on Radix, CVA, Lucide); overlays mount in one top-level layer under document.body (Radix default)   // v9 (M2)
// 9.2a api: generated SDK (Hey API) + the one transport + recordClient; Problem Details → typed AppError   // v9 (B2, I2, I12)
interface AppError { status: number; code: string; correlationId: string; errors: FieldError[]; findings: FindingOut[]; retryAfter?: number }
function send(req: TransportRequest): Promise<TransportResponse>   // the only caller of fetch: CSRF header, dispatch by code, retry policy, 401 handling (4.9.2)
function registerSessionHooks(hooks: { currentActor(): string | null; onExpired(): void }): void
  // v10 (C19): session (9.2b) registers these at start-up; send reads the actor and reports expiry through them, so api never imports session
function recordClient(rt: string): RecordClient                     // v9 (I2; pending owner decision §8 row 57)
interface RecordClient {
  meta(): Promise<RecordTypeMeta>; list(spec: QuerySpecIn): Promise<PageOut>; get(id: string): Promise<RecordOut>
  create(body: CreateBody, opts?: WriteOpts): Promise<RecordOut>; update(id: string, body: UpdateBody, opts?: WriteOpts): Promise<RecordOut>
  lifecycle(id: string, op: "deactivate" | "reactivate" | "delete", body: LifecycleBody, opts?: WriteOpts): Promise<RecordOut | null>
  action(id: string | null, action: string, body: ActionBody, opts?: WriteOpts): Promise<ActionResultOut>
  reveal(id: string, field: string): Promise<RevealOut>             // v9 (I4); v10: MVP (pending owner decision §8 row 61)
}
interface WriteOpts { idempotencyKey?: string; signal?: AbortSignal }   // a key only from build step B6 (§4.6 Idempotency)
// 9.2b session: actor, permissions, features, BroadcastChannel, query-key root · i18n: message catalog, ICU, zone, number and money formatting   // v9 (I1, I6, I12)
// v9 (I3): every metadata type is generated from the OpenAPI components of /meta and /app-config, never written by hand
type RecordTypeMeta = components["schemas"]["RecordTypeMetaOut"]; type FieldMeta = components["schemas"]["FieldMetaOut"]
type AppConfig = components["schemas"]["AppConfigOut"]
// values: INSTANT and DATE stay strings until formatted; DATE never via new Date; decimals stay strings (no parseFloat, no Number)
// 9.3 record runtime
function useRecordType(key: string): RecordTypeMeta                 // from /meta, cached by TanStack Query under the actor root
const fieldRenderers: Registry<FieldKind, { cell; filter; input; display }>   // one entry per kind
function useRecordForm(rt: string, base: RecordOut | null): RecordForm   // v9 (B1): dirty tracking, body building, findings, stale review
function defineRecordPage<T>(key: string, opts?: { header?; tabs?: TabDef<T>[]; slots?: SlotMap<T>; lines?: { part; columns? } }): RecordPageDef<T>
interface Contribution { id: string; rank: number; permission?: string; feature?: string }   // slots, nav; v9 (M6): no permission = any signed-in actor
// 9.4 pages: ListPage · RecordPage · FormPage/FormDialog · MasterDetailForm · ConfigPage · TreePage · SettingsPage · admin pages · WorkQueuePage
//            · ImportWizard (upload, preview with findings, commit, error file) · ReportRunner (params, run, download) · DashboardPage (MetricDef tiles)   // v7 (M4)
// 9.5 shell: AppShell (sidebar, topbar, user menu) · nav from /app-config · RouteGuard · ErrorBoundary · NotificationCenter · SessionExpiredDialog
```

#### 4.9.1 Ranks, stack and routing (I12, M1, M2, M3)

- *Ranks* (I12). 9.1 `ui` · 9.2a `api` · 9.2b `session`, `i18n` · 9.3 `records` · 9.4 `pages` · 9.5 `shell`. `session` reads `/app-config` and `i18n` loads the catalog through `api`, so `api` sits one sub-rank lower; `session` and `i18n` stay siblings and never import each other. Sub-ranks compare by number, then letter (9.2a < 9.2b < 9.3); `layers.json` carries them as written and the boundaries lint applies the §3 rule unchanged.
- *Stack.* React, TypeScript, TanStack Query, TanStack Router (the PRD stack), the generated SDK (Hey API), shadcn primitives on Radix. Each module's routes load lazily and are split into their own chunk; the shell and 9.1–9.3 are in the main chunk (M1).
- *Deep links* (M1; UIX-02). Every list (with its search params), record, record tab and dialog that has a page of its own has a URL. Search params are typed and validated by the router; an invalid param is dropped with a warning, never thrown.
- *Overlays* (M2). Dialogs, menus, popovers, tooltips and toasts mount in one top-level layer at the end of `document.body` (the Radix default), so no `overflow` or stacking context of a page clips them.
- *Widths and density* (M3). The core flows (sign in, list, search, record, create, edit, findings, deactivate) work at desktop and mobile widths (UIX-11, P0): tables collapse to a card list below the small breakpoint and dialogs become full-screen sheets. A compact/comfortable density preference arrives with user preferences in build step B16 (CFG-07).

#### 4.9.2 Transport (v9 B2; 9.2a `api`)

One function, `send`, is the only code that calls `fetch`. The generated SDK is configured to call it, and so is `recordClient`. ESLint (`no-restricted-globals: fetch`, `no-restricted-imports` for HTTP client libraries) fails any other use outside `platform/api/`.

- *CSRF.* On every unsafe method (`POST`, `PATCH`, `PUT`, `DELETE`) `send` reads the `__Host-csrf` cookie at send time and sets `X-CSRF-Token` (§4.8 *Transport*). Requests are same-origin with `credentials: "same-origin"`; no CORS mode is used.
- *Dispatch by code.* A non-2xx answer is parsed as `ProblemDetails` into `AppError`. Callers branch on `code` only (4.9.9), never on `title`, `detail` or the status alone; one status carries several meanings (409 is `needs_decision`, `record.stale`, `request.retry`, `idempotency.*`, `approval.pending` or `work.already_claimed`). A body that is not Problem Details becomes `code = "client.unexpected_response"` with the status kept.
- *Retries.* TanStack Query's default retry is replaced for queries and mutations alike: a 4xx is never retried, so one denial writes one `denied` AuditLog row and at most one SecurityEvent (§4.4). Only 503 (`query.timeout`, `request.timeout`) and 409 `request.retry` are retried, at most twice, after `Retry-After` when present, else 0.5 s and 2 s. A read (`GET`) may retry as above. A write is retried automatically only when it carries an `Idempotency-Key`, and with the **same** key; before build step B6 no key is sent (a key would be 422 `idempotency.unsupported`), so a failed write is not retried by the client and the user sees the error with a "Try again" button. 429 `rate.limited` is never retried; the message states the seconds from `Retry-After`.
- *Idempotency key* (from build step B6). `useRecordForm` and the action hooks create one key (a random 128-bit value in `[A-Za-z0-9_-]`) when the user presses submit, and keep it for that intent: the automatic retries and the findings resend (4.9.5) reuse it, since the canonical body excludes `_acks` (§4.8 *Wire format*). A changed body (after a stale review, or an edit after an error) is a new intent with a new key.
- *401.* `auth.required` on any request clears the TanStack Query cache and marks the session expired through the `onExpired` hook that `session` registered (v10, C19). If a form is dirty, the `SessionExpiredDialog` opens instead of a navigation: "Sign in again" opens `/auth/login?return_to=<current path>` in a new window, the edits stay in memory, and the form can resubmit once the login signal (4.9.3) names the same actor. Otherwise `send` navigates once to `/auth/login?return_to=<current path>`. A 401 from a background request (polling, prefetch) never navigates by itself; it only marks the session expired, and the next user action takes one of the two paths above.
- *Redirect loop guard.* Before navigating to sign-in, `send` writes a one-shot marker with a timestamp to `sessionStorage`. If the first `/app-config` after a sign-in still answers 401 while the marker is under 60 s old, the shell shows a "sign-in did not complete" page with the correlation id and a manual retry link instead of redirecting again; a successful `/app-config` removes the marker.
- *Correlation id.* Every error message and the error boundary show `correlation_id` (from the body, else `X-Correlation-ID`) with a copy button (UIX-12).
- *Abort.* Navigation away aborts in-flight reads (`AbortSignal`); a write is never aborted by the client once sent, because the server commits under a shielded scope (§4.8 *Unit of work owner*).

#### 4.9.3 Session, actor and cache (v9 B3 interim rule, I1; 9.2b `session`)

- *Bootstrap.* `/app-config` gives the actor (kind and id), permissions, features, locale, zones, preferences version and currency registry (§4.8). The shell renders nothing that needs a permission before it arrives. L9 fetches `/app-config` with `cache: "no-store"` on the first load of a page and after any actor change; later checks revalidate by ETag, which from v9 includes the actor id and the preferences version (B3, L8 touch in §4.8 *Metadata caching*).
- *Query keys.* Query keys are built in 9.2b `session` (`query-keys`), not in `api` (v10, C19). Every query key starts with `["actor", <kind>:<id>]`, so one actor's data can never answer another actor's query, even within one tab. The query cache lives in memory only: no persister, no IndexedDB. `localStorage` and `sessionStorage` hold nothing but the non-sensitive return path and the one-shot redirect marker (4.9.2).
- *Actor change across tabs* (I1). The session module opens a `BroadcastChannel("platform.session")`. After a successful `/app-config` that follows a sign-in, the tab posts `{type: "login", actor}`; logout posts `{type: "logout"}`. A tab that receives `logout`, or `login` with a different actor, does a hard reload (`location.reload()`), which drops its cache and any form; a same-actor `login` lets a waiting `SessionExpiredDialog` resubmit. On `visibilitychange` to visible and on window focus, the tab revalidates `/app-config`; an actor that differs from the one in memory triggers the same hard reload. Forms record the actor at mount, and `send` refuses an unsafe request from a form whose actor differs from the current one, read through the `currentActor` hook `session` registers at start-up, so 9.2a never imports 9.2b (v10, C19) (`client.actor_changed`, shown as "you are now signed in as someone else; reload"), so a submit can never save one user's edits under another user's CSRF cookie.
- *Logout.* `POST /auth/logout` (CSRF header), then the cache is cleared, the logout signal is posted and the shell navigates to the signed-out page; the server's `Clear-Site-Data: "cache"` covers the HTTP cache (§4.8).

#### 4.9.4 Metadata and the record client (I2, I3, M5; 9.2a, 9.3)

**Field metadata** (I3; L8 touch). `/meta` answers a declared Pydantic model, `RecordTypeMetaOut` with `FieldMetaOut` entries, so OpenAPI exports its schema and the SDK generator emits the TypeScript types; nothing in 9.2–9.5 declares a metadata type by hand. The values are the ones L1, L4 and L6 already define, computed **as the actor**:

| `FieldMetaOut` member | Source | Client use |
|---|---|---|
| `name`, `kind`, `label`, `help` | `FieldDef` (labels resolved in the request locale) | every renderer |
| `ref`, `enum` (value and label pairs) | `FieldDef.ref`, `enum` | pickers, labels |
| `zone_field`, `currency_field`, `unit_field`, `precision` (p, s) | `FieldDef` | 4.9.8 formatting and inputs |
| `required`, `nullable` | column NOT NULL, `FormUse.required` | the empty-to-null rule (4.9.5) |
| `writable_on` (`create`, `update`) | membership of the type's C and U DTOs | system-owned fields are never sent |
| `form` (`section`, `widget`, `editable_when`) | `FormUse` | layout; `editable_when` is a hint, the server lock is the gate |
| `sensitivity`, `masked`, `revealable` | `FieldDef.sensitivity`, `FieldPolicy` as the actor | mask display, Reveal control (4.9.6) |
| `query` (`sort`, `filter`, `search`, `group`, `total`) | `queryable(ctx, use)` per use (§4.6), not the static `ListUse` | which controls a list offers |
| `operators` | the per-kind allowlist (§4.6 *Filters and search*) | filter editor |
| `list_visible` | `ListUse.visible` | default columns |

`RecordTypeMetaOut` adds `key`, `label`, `kind`, `id_type`, `title_field`, `number_field`, `status_fields`, `capabilities`, `actions`, `allowed`, `q_fields` (the fields `q` covers for this actor, §4.6) and `limits` (`max_filters`, `max_in`, `max_sort`, `max_q`, `max_offset`, `count_cap`, `page_sizes`).

**Record client** (I2; pending owner decision §8 row 57). Generic pages (`ListPage`, `RecordPage`, `FormPage`, `ConfigPage`, `TreePage`) work for any `rt`, but the generated SDK has one operation per type. They therefore call `recordClient(rt)`: a thin typed wrapper over `send` that builds the §4.8 paths (`/api/v1/{rt}`, `/{rt}/-/meta`, `/{rt}/{id}`, `/{rt}/{id}/actions/<action>` …) and types bodies and answers with the shared OpenAPI components (`PageOut`, `RecordOut` with `_allowed`, `_masked` (v10) and `warnings`, `ProblemDetails`, `ActionResultOut`). Field values are typed through the generated `FieldMeta`, not per type. Module code that knows its type calls the per-type SDK functions instead. Neither path calls `fetch`.

**Ids** (M5). The client treats every id as an opaque string: in URLs, query keys, `versions` maps and `_acks` maps it is `String(id)`, and the client never does arithmetic on one. The wire format is unchanged (§4.8). Note: an `IntKey` above 2^53 would lose precision as a JSON number; a single-organization installation does not reach that range, and string ids on the wire stay a candidate for a later API version (§8 row 49).

#### 4.9.5 Write rules (v9 B1; 9.3 `useRecordForm`)

`useRecordForm` is the only way a page writes a record; `FormPage`, `FormDialog`, `MasterDetailForm` and `ConfigPage` use it.

- *Base and dirty set.* The form keeps the record as loaded (`base`, with its `version`) and a dirty set: a field is dirty only after a user edit that leaves its value different from `base`. Resetting a field to its base value removes it from the set.
- *PATCH body.* `{"version": base.version, <dirty fields>}` and nothing else (§4.6 *Write DTOs and PATCH*). `version` is always sent on a Versioned type. Fields not in `writable_on.update` are never sent.
- *Empty and null.* Clearing an input sends an explicit `null` only when `FieldMeta.nullable` is true. On a non-nullable field an empty input is a client-side "required" error and the submit is blocked; the server would answer 422 `field.required`. An untouched empty field is never sent, so it cannot clear stored data.
- *Masked fields.* A field whose `masked` is true (on the wire: `null` and named in `_masked`; pending owner decision §8 row 61) shows the mask display, not an input value: the input starts empty with a "hidden" placeholder, the `null` is never placed in form state, and `_masked` is never sent. The field becomes dirty only when the user types a new value (or presses its clear button, which sends `null` where nullable). Nothing masked therefore goes back to the server, so a user without the reveal permission can edit every other field of a record (422 `field.mask_token` cannot occur through the form; MVP gate G1).
- *Create.* `POST` sends the fields the user set plus the defaults the form shows, never untouched optional fields, so server defaults apply.
- *Stale version* (CRUD-10, UIX-07). 409 `record.stale` opens a review dialog. It fetches the current record and lists, per dirty field, the base value, the current server value and the user's value. The user can apply their edits on top of the current version (the form's `base` becomes the fresh record, the dirty set is kept, a new body and, from build step B6, a new key) or discard them. The client never resubmits on its own.
- *Findings* (`FindingsDialog`). 409 `needs_decision` opens the dialog with every finding, labelled from its code and params. A CONFIRM finding needs the user's explicit confirm; a REASON finding needs reason text, sent as `_reason`. On confirm the client resends **the same body** plus `_acks` (the `ack` values of exactly the findings the user confirmed) and `_reason`, with the same idempotency key. An ack is never sent without that user action, never stored for later and never reused for another body or version. BLOCK findings (422) are shown as errors at their field or in an error summary and have no confirm control; their `ack` is null.
- *Warnings.* After a 2xx, `warnings[]` from the response are shown as a non-blocking notice on the saved record (§4.6 *Command flow*).
- *Pending gate* (CRUD-04). Submit, confirm and every action button are disabled while the mutation `isPending`, and the handler itself returns early when a submission is in flight, so a double click cannot send two writes.
- *Field errors.* 422 `errors[]` attach to fields by `loc`; errors for fields not on the page go to the error summary. The input value is never echoed from the server (§4.8).
- *Unsaved guard.* Navigating away from a dirty form asks for confirmation; the router blocker and `beforeunload` both apply.

#### 4.9.6 Reveal (I4; §8 rows 31, 60; MVP, pending owner decision §8 row 61)

- *Masked display* (v10). A masked field arrives as `null` with its name in the record's `_masked`; the renderer shows the mask display ("hidden"), never an empty value.

- *Route* (L8 touch). `POST /api/v1/{rt}/{id}/reveal` with `{"field": "<name>"}` runs `FieldPolicy.reveal` (§4.4): `may(read)` first (404 as for any read), the field's reveal permission (else 403 `field.reveal_denied`), the per-actor limit (429 `rate.limited`, 30 per hour, §4.8), one AuditLog row. The answer `{"field", "value"}` carries `Cache-Control: no-store`.
- *Control.* A field whose `/meta` entry says `revealable` shows an explicit Reveal button next to its mask display (PRV-01). Nothing reveals on hover, focus, load or print.
- *Holding the value.* The revealed value lives in a query with `staleTime: Infinity`, `gcTime: 0`, no refetch on focus, mount or reconnect, and no retry; it is dropped when the user leaves the record or the record is refetched with a new version. Each reveal is one deliberate request, because each one spends the actor's quota and writes an AuditLog row.
- *429.* The control shows "reveal limit reached, try again in N minutes" from `Retry-After`; it is never retried automatically.
- A revealed value is display only: it is not copied into form state, so 4.9.5 still never sends a value the user did not type.

#### 4.9.7 Lists (I5, M7; 9.3 tables, 9.4 `ListPage`)

- *URL state* (CRUD-02). `q`, filters, sort, page and page size live in the route's typed search params, so a list can be bookmarked, shared and restored with back and forward. A filter value on a field of PERSONAL or higher is kept in router state only, not in the URL.
- *Offered controls.* Sort, filter, search and group controls are offered only where `FieldMeta.query` allows that use for this actor; the search box says which fields `q` covers (`q_fields`). Filter operators come from `FieldMeta.operators`. `!=` and `not_in` are labelled "is not (empty values excluded)", and `empty` is offered as its own filter (§4.6 M4).
- *Limits.* The editor stops at `limits.max_filters` (20) filters, `max_in` (500) values in one `in`, `max_sort` (3) sort keys and `max_q` (200) characters, so the user meets the limit in the UI before the server's 422 `query.limit`.
- *Offset depth.* Offset paging runs to `page × size ≤ max_offset` (10 000). Beyond it, and on any `query.limit`, the list shows "too many rows to page through: refine the filters" with the active filters in view. From build step B11 the list switches to keyset paging ("next" only) instead.
- *Counts.* `total_capped` shows "10 000+"; keyset pages show no total (§4.6 *Counts*, §8 row 37).
- *Saved views.* `query.field_dropped` from a stored view or layout is shown as a warning naming the dropped field's label; the view still loads (§4.6 M5).
- *Audit log page* (M7). The MVP audit-log admin page is offset-only, so it shows the same "refine the filters" message (with its date-range and actor filters) at the offset cap.

#### 4.9.8 Time, money and numbers (I6; 9.2b `i18n`; pending owner decision §8 row 56)

- *Display zone.* INSTANT values are shown in the user's zone from preferences, else the business zone (`/app-config` carries both; §4.1). The zone abbreviation is shown next to an INSTANT whenever the display zone differs from the business zone (pending owner decision §8 row 56). TIME and LOCAL_DATETIME use their `zone_field`.
- *Date filters on INSTANT fields.* The filter editor sends DATE strings (`YYYY-MM-DD`); the server compiles them to business-zone days (§4.6, §8 row 38), and the editor states "days in <business zone>".
- *Today.* "Today", date defaults and relative ranges use the business-zone date (`Intl.DateTimeFormat` with `timeZone = business_zone`), never the browser's local date.
- *Dates.* A DATE stays a `YYYY-MM-DD` string; it is formatted from its parts with `timeZone: "UTC"`, never through `new Date(string)` in the local zone. Date inputs read and write `input.value`; `valueAsDate` is banned by lint.
- *Money.* MONEY is formatted with `Intl.NumberFormat(locale, {style: "currency", currency, minimumFractionDigits: m, maximumFractionDigits: m}).format(decimalString)`, where `m` is the currency's minor units from the currency registry in `/app-config` (L8 touch); the string overload keeps exact decimals. Where a browser lacks the string overload, 9.2b formats the digits from the string itself; it never converts to `Number`.
- *Numbers.* Number inputs are text inputs with a locale-aware parser that returns a normalized decimal string (or a field error); `valueAsNumber`, `parseFloat` and `Number()` on field values are banned by lint in 9.3. QTY shows its `unit_field`; PERCENT is 0–100.

#### 4.9.9 Errors by code (I9; UIX-10, UIX-12)

| `code` | Status | The client shows |
|---|---|---|
| `record.not_found` | 404 | "not found" page (the same for missing and concealed records, §4.4) |
| `route.not_found` | 404 | "not found" page; also an unreadable type's `/meta` |
| `feature.disabled` | 404 | "unavailable" page, never "forbidden" (CFG-09/10) |
| `scope.action_denied`, `scope.write_out_of_scope`, `field.read_only`, other 403 codes | 403 | "forbidden" message; the page stays, the action is withdrawn |
| `auth.required` | 401 | 4.9.2 *401* |
| `needs_decision` | 409 | `FindingsDialog` (4.9.5) |
| `record.stale` | 409 | stale review (4.9.5) |
| `request.retry` | 409 | automatic retry (4.9.2), then the error |
| `idempotency.in_progress`, `idempotency.key_reused` | 409 | "this request is still being processed" / a new intent needs a new key; never retried with a changed body |
| `approval.pending` | 409 | "awaiting approval"; refetch the record and its approval |
| `work.already_claimed` | 409 | "already claimed by someone else"; refresh the queue (4.9.13) |
| `request.invalid`, `field.*`, `BusinessError` codes | 422 | field errors and BLOCK findings (4.9.5) |
| `query.*` | 422, 503 | list messages (4.9.7); `query.timeout` after its retries |
| `rate.limited` | 429 | wait message from `Retry-After` |
| `internal`, `client.unexpected_response` | 500, other | generic error with the correlation id |

`RouteGuard` uses `/app-config` permissions and features to hide routes the actor cannot use, but a direct URL still loads and shows whatever the server answers, mapped by this table.

#### 4.9.10 Browser security (I7, I8; pending owner decision §8 row 58)

**Styles under the CSP** (I7). The SPA's CSP has `style-src 'self'` and `index.html` is static, so no per-request nonce exists (§4.8 *Transport*). A `<style>` element or `style=` attribute in markup injected at run time is blocked; style properties set through the CSSOM (`element.style.x = …`) are not. Some primitives inject `<style>` elements (scroll locking under modal dialogs, toast libraries). Rules (pending owner decision §8 row 58):

- The Playwright suite runs against a build served with the production headers (the platform's static handler) and fails on any `securitypolicyviolation` event.
- A primitive that injects `<style>` is configured to use classes from `tokens.css` instead, or is replaced. A `'sha256-…'` source is added to `style-src` only for a fixed injected text and is listed in the install report (an L8 configuration change, made only if needed). `'unsafe-inline'` is never added.

**XSS rules** (I8).

- URL and EMAIL renderers link only `http:`/`https:` and `mailto:` targets; any other scheme renders as plain text. Every `target="_blank"` link carries `rel="noopener noreferrer"`.
- `dangerouslySetInnerHTML` is banned by lint, with one exemption: the `Markdown` component in 9.1, which renders the sanitized Markdown subset of §4.7 *Collaboration* through an allowlist sanitizer (no raw HTML; links `http(s)`/`mailto` only).
- File preview is offered only for the inline allowlist of §4.7 *Files* (raster images, PDF). Images use `<img src>`; a PDF opens in a new tab on its download URL, because `/api` responses carry `frame-ancestors 'none'` and cannot be framed. A browser test checks that a PDF served with `Content-Security-Policy: sandbox` renders in Chromium; where it does not, PDFs are offered as downloads only.
- Text from the server (labels, record values, finding params) is rendered as React text, never as HTML.

#### 4.9.11 Language and accessibility (I10; pending owner decisions §8 rows 54 and 55)

- *Messages* (pending owner decision §8 row 54). The client formats messages with ICU from `code` + `params`. Its catalog is the server's `MessageCatalog`, exported per locale as a content-hashed static file by the CLI `export-messages` (deterministic, no database, like `export-openapi`; L8 touch), so one source of truth serves the server and the client (LOC-01/04). A code with no entry shows a generic message with the correlation id.
- *Direction* (pending owner decision §8 row 55). Styles use logical CSS properties (`margin-inline-start`, `inset-inline-end`, …), and the document's `dir` and `lang` come from the locale. RTL testing is deferred to LOC-09 (P3).
- *Accessibility* (UIX-11 P0, NFR-11 P1, TST-11 P1; target **WCAG 2.2 AA**).
  - `eslint-plugin-jsx-a11y` runs in CI on all of `frontend/src`.
  - The Playwright suite runs axe on every P0 page and dialog it visits; a serious or critical violation fails the run (pending owner decision §8 row 59).
  - Dialogs (`FindingsDialog`, the stale review, `SessionExpiredDialog` and every `FormDialog`) trap focus while open and return it to the control that opened them; `FindingsDialog` is an `alertdialog`.
  - Toasts and saved notices use a polite `aria-live` region; findings and form error summaries an assertive one, and the summary links to each field (`aria-invalid`, `aria-describedby`).
  - Lists use table semantics; with a bulk bar they become a grid with keyboard row selection (arrows to move, Space to toggle, Shift+Space for a range, a select-all header checkbox) and the selected count announced.
  - Token pairs are checked for contrast in CI (4.5:1 text, 3:1 non-text and focus indicators); focus is always visible; targets are at least 24 × 24 CSS px (WCAG 2.2 SC 2.5.8); motion respects `prefers-reduced-motion`.

#### 4.9.12 Type gate and contract drift (I11; TST-07)

- `tsc -b` runs in CI against the real project configuration (every referenced `tsconfig`), with `noEmit`. Any `TS5xxx` diagnostic (configuration and deprecated-option errors such as TS5101, which can make a run check nothing) fails the step, and the step prints the number of files checked, which must exceed a floor.
- *Negative control.* A canary file with a deliberate type error lives outside the normal include. The CI step first runs `tsc -b` with the canary included and requires a failure naming that file; then it runs the normal build and requires success. A gate that silently checks nothing fails the first run.
- *SDK drift.* CI runs `export-openapi`, regenerates the SDK and the metadata types, and requires `git diff --exit-code` on the generated directory; the same is done for the `export-messages` catalog files.
- Generated files carry a "generated, do not edit" header; the drift check fails any hand edit, and the lint excludes them from formatting fixes.

#### 4.9.13 Client contracts for P1 surfaces (I14, M4)

- *Bulk* (build step B11; CRUD-08). An explicit selection sends `{"ids", "versions"}` with the version each row showed. "Select all matching" sends the list's `QuerySpec` and the confirm dialog says the count is re-checked at run time (§8 row 40). A 409 `needs_decision` lists findings per record; the dialog groups them by record and sends `_acks` as `{id: [digest, …]}` for the records the user confirmed. The answer's per-record `Outcome`s are shown in a result table (done, skipped with reason, failed with code). A 202 with a job ref shows a progress panel fed by polling the job until it ends; the inline cap is 500 rows (§8 row 39).
- *Approval tab* (build step B9; WFL-02). The decide controls send the decide action with `expected_version` = the record version on screen; reject and return require a comment before the button enables (§4.5 M7). After any decision, and on 409 `record.stale` or `approval.*`, the client refetches the record, its approval and the work queue.
- *Work queue* (build step B8; WFL-04). Claim sends one request; 409 `work.already_claimed` shows "already claimed" and refreshes the queue; it is never retried.
- *Polling* (M4; NTF-07). Polling queries (notifications, job progress, work queue) stop while the tab is hidden (`refetchIntervalInBackground: false`) and refetch once when it becomes visible.

#### 4.9.14 Tests (I13; TST-05, TST-07, TST-11)

- *Vitest* (TST-05, P0), component and unit tests: each `fieldRenderers` entry (cell, filter, input, display) per kind, including DATE without `new Date` and MONEY from a string; every write rule of 4.9.5 (dirty fields only, explicit `null` only where nullable, nothing masked sent (neither a masked field's `null` nor `_masked`; v10), `version` always sent, stale review keeps edits, findings resend = same body + confirmed `_acks` + `_reason`, BLOCK has no confirm, no ack without a user action, `warnings[]` shown, double submit sends one request); the transport (CSRF header on unsafe methods, a 403 sent once, 503 and `request.retry` retried with the same key, no write retry without a key, 401 navigates once and the loop guard stops a second, a dirty form gets the dialog, dispatch by code); `RouteGuard`; the error states of 4.9.9; reveal not refetched; a masked `null` named in `_masked` rendered as the mask display (v10).
- *Playwright* (P0 flows, under the production CSP, with axe): sign-in, Contact list and CRUD, an edit by a user without the reveal permission succeeds, a holder of it reveals the email (v10, pending owner decision §8 row 61), denied access, actor change in a second tab forces a reload, no CSP violation.
- *Gates:* the type gate with its canary, SDK and catalog drift, jsx-a11y, the boundaries lint with sub-ranks, the bans on `fetch`, `dangerouslySetInnerHTML`, `valueAsDate` and `valueAsNumber`.
- Visual regression stays P2 (TST-13, UIX-15; pending owner decision §8 row 59).

#### 4.9.15 Pages and components

Default record-page tabs come from kind and capabilities: **Details** (always), **Lines** (DOCUMENT with a PART), **Related** (DocumentFlow), **Files** (Attachable), **Approval** (gated machine), **Activity** (timeline P1, comments P2), **History** (Audited).

| Component | Responsibility | PRD | P |
|---|---|---|---|
| Tokens, primitives (shadcn, CVA, Lucide) | Accessible, themed building blocks; overlays in one top-level layer; no injected `<style>` under the CSP | UIX-03..05, UIX-09/11 | P0 |
| `send`, `recordClient`, `AppError`, `registerSessionHooks` (9.2a) | One transport: CSRF, dispatch by code, retry policy, 401 with loop guard; generic typed record client; actor and expiry through injected hooks (v10, C19) | API-08/09, UIX-12 | P0 |
| Session, i18n (9.2b) | Actor and cache rooted at the actor, query keys (v10, C19), cross-tab signal; ICU messages; zone, money and number formatting | UIX-12, LOC-01/02 | P0 |
| `useRecordType`, `fieldRenderers` | The client half of each record type, from generated `/meta` types | CRUD-01/03/07 | P0 |
| `useRecordForm`, `ListPage`, `FormPage`, `RecordPage`, `ActionBar`, `FindingsDialog` | Generic list, form, detail and commands; write rules; the dialog handles REASON and CONFIRM | CRUD-01..06, CRUD-10, UIX-06/07 | P0 |
| Reveal control | Explicit, audited reveal of one masked field | PRV-01 | P0 (pending owner decision §8 row 61) |
| `MasterDetailForm`, `TreePage`, saved views, bulk bar | Lines, trees, views, bulk with its client contract | CRUD-08/11/12, ORG-05 | P1–P2 |
| `AppShell`, nav, `RouteGuard`, error boundaries, `SessionExpiredDialog` | Shell, permission-aware navigation, errors by code | UIX-01/02/10/12 | P0 |
| `WorkQueuePage`, `NotificationCenter`, global search | Cross-module surfaces; polling paused while hidden | WFL-04, NTF-04, NTF-07, REP-08 | P1–P2 |
| `ImportWizard`, `ReportRunner`, `DashboardPage` (v7, M4) | Import with preview and error file; report run and download; metric tiles | REP-01..07 | P1 (dashboard and runner), P2 (schedules) |
| Type gate, a11y and CSP checks | `tsc -b` with canary, SDK drift, jsx-a11y, axe, production-CSP e2e | TST-05/07/11, NFR-11 | P0 (lint, axe in P0 flows), P1 (full NFR-11 audit) |

## 5. Declaration API

### 5.1 A master record: Contact

v10 (P1, C3; pending owner decision §8 row 65). The MVP declaration of `Contact` and its whole `crm` module (`ContactType`, DTOs, permissions with the reveal key, `UniqueEmail`, the name search index, services) is in §7.1 *The MVP `crm` module*; that is the reference record of gate G1. `Contact` later gains two capabilities in the build steps that build them:

```python
class Contact(Record, Scoped, Sourced, Attachable, IntKey, Audited, Versioned, Deactivatable, Base,
              record_type="crm.contact", kind=RecordKind.MASTER, label="Contact", title_field="name",
              read="crm.contact.read", write="crm.contact.manage",
              scoped={"access": {"unit": "unit_id"}},
              attachable={"max_bytes": 10 * 2**20},                                  # build step B12
              sourced={"system_field": "source_system", "external_id_field": "source_id",
                       "provenance_field": "provenance"}):                            # build step B14
    ...                                                                               # the MVP columns of §7.1, plus:
    source_system: Mapped[str | None] = mapped_column(String(50))
    source_id: Mapped[str | None] = mapped_column(String(200))
    provenance: Mapped[str] = mapped_column(String(20), default="manual")           # set once; system-owned (no DTO may declare it)
    # unique (source_system, source_id) → ConstraintCode("crm.contact.source_taken", "uq_crm_contact_source_system")
```

### 5.2 A document with lines and a number series: Request

```python
REQUEST_NO = NumberSeries("svc.request", pattern="REQ-{yyyy}-{seq:05}", reset="year", gap_policy=GapPolicy.NO_REUSE)
REQUEST_FLOW = StateMachine("request", field="status", initial="draft", terminal=("closed", "cancelled", "rejected"), edges=(
    Edge("draft", "submitted", "submit", "action.submit", permission="svc.request.edit"),
    # v5 (B1, B2): the four gated edges leave "submitted"; each has a key; decisions use scope "approve"
    Edge("submitted", "approved", "approve", "action.approve", permission="svc.request.approve", scope_action="approve"),
    Edge("submitted", "rejected", "reject", "action.reject", permission="svc.request.approve", scope_action="approve", requires_reason=True),
    Edge("submitted", "draft", "return", "action.return", permission="svc.request.approve", scope_action="approve", requires_reason=True),
    Edge("submitted", "draft", "recall", "action.recall", permission="svc.request.edit"),
    Edge("approved", "draft", "reopen", "action.reopen", permission="svc.request.reopen", requires_reason=True),   # unlock_edge: voids the approval (B3)
    Edge("approved", "closed", "close", "action.close", permission=UseWrite.WRITE),          # explicit fallback to write
    Edge("draft", "cancelled", "cancel", "action.cancel", permission=UseWrite.WRITE, requires_reason=True),
))
class Request(Record, Stateful, Sequenced, Lockable, Totals, Owned, Scoped, Attachable, UuidKey, Audited, Versioned, Base,
              record_type="svc.request", kind=RecordKind.DOCUMENT, label="Request",
              title_field="number", read="svc.request.read", write="svc.request.edit",
              stateful={"machines": (REQUEST_FLOW,)},                                   # v10 (S1): every capability kwarg nested
              sequenced={"series": "svc.request", "field": "number"},                   # number_field comes from sequenced["field"]
              lockable={"locked_when": {"request": ("approved", "closed")}, "editable_after_lock": ("note",),
                        "unlock_edge": "reopen"},                                       # v5 (M6, B3); "submitted" is locked by the gate
              totals={"sums": {"total": ("svc.request_line", "amount")}, "quantize_at": "total"},   # v5 (I9)
              owned={"owner_rule": "creator"}, scoped={"access": {"unit": "owner_unit_id"}},
              attachable={"max_bytes": 20 * 2**20}):
    __tablename__ = "svc_request"
    number: Mapped[str] = mapped_column(String(30), unique=True)   # uq_svc_request_number (v10, S5: its ConstraintCode below)
    status: Mapped[str]; contact_id: Mapped[int] = mapped_column(ForeignKey("crm_contact.id"))
    contact_name: Mapped[str]
    needed_by: Mapped[date | None]; note: Mapped[str | None]
    currency: Mapped[str] = mapped_column(String(3))   # v5 (I8)
    total: Mapped[Decimal] = mapped_column(Numeric(19, 4))   # computed by Totals, never client-written
Request.__fields__ = fields_of(Request, overrides={
    "total": FieldDef("total", FieldKind.MONEY, currency_field="currency"),   # v10 (S2): declared MONEY, not inferred as DECIMAL
    "contact_name": FieldDef("contact_name", FieldKind.TEXT, snapshot_of=("contact_id", "name")),
})
class RequestLine(Record, UuidKey, Audited, Base, record_type="svc.request_line", kind=RecordKind.PART,
                  label="Request line", read="svc.request.read", write="svc.request.edit",
                  parent="svc.request", parent_key="request_id"):
    __tablename__ = "svc_request_line"
    __part_of__ = PartOf(Request, "request_id")
    request_id: Mapped[uuid.UUID]; line_no: Mapped[int]; asset_id: Mapped[int | None]
    description: Mapped[str]; qty: Mapped[Decimal]; uom: Mapped[str]; amount: Mapped[Decimal]
RequestLine.__fields__ = fields_of(RequestLine, overrides={
    "qty": FieldDef("qty", FieldKind.QTY, unit_field="uom"),        # v10 (S2): "uom", so no clash with the access field "unit"
    "amount": FieldDef("amount", FieldKind.MONEY, currency_field="root.currency"),   # v10 (S2): the root's currency (I9)
})
SERVICE_DESK = Module(name="svc", version="1", depends_on=("crm",),
    records=(Request, RequestLine),
    definitions=(
        PermissionDef("svc.request.read", ...), PermissionDef("svc.request.edit", ...),
        PermissionDef("svc.request.approve", ..., privileged=True), PermissionDef("svc.request.reopen", ..., privileged=True), REQUEST_NO,
        ConstraintCode("svc.request.number_taken", "uq_svc_request_number"),                                 # v10 (S5)
        ApprovalGate("svc.request.approval", "svc.request", "request", "svc.request.approval",
                     approve_edge="approve", reject_edge="reject", return_edge="return", recall_edge="recall",   # v5 (B1)
                     when=Criteria(all_of=(Condition("total", ">=", Money(Decimal("1000"), "EUR")),))),
                     # v5 (I8): a Money threshold; a record in a currency no condition names needs approval (fail closed)
        ApprovalDefinition("svc.request.approval", 1,
                           steps=(StepDef(1, "step.unit_head", UnitHead("owner_unit_id", role="svc.unit_head")),)),   # v10 (S6)
        NotificationType("svc.request.approved", "request", {"email"}, "request_approved",   # v10 (S8): "inapp" comes with the P2 center
                         recipients=Owner(), on=StatusChanged,                                 # v10 (S6): Owner, §4.7
                         when=Criteria(all_of=(Condition("status", "=", "approved"),))),
        # v10 (S3): no AccessField here; "unit" is the platform access field contributed by org (§4.4)
    ))
```

### 5.3 A config table: AssetType

```python
class AssetType(Record, IntKey, Audited, Deactivatable, Base,
                record_type="assets.asset_type", kind=RecordKind.CONFIG, label="Asset type", title_field="name",
                read="assets.read", write="assets.config"):
    __tablename__ = "assets_asset_type"
    code: Mapped[str] = mapped_column(String(20), unique=True); name: Mapped[str]; service_interval_days: Mapped[int]
    # unique code → ConstraintCode("assets.asset_type.code_taken", "uq_assets_asset_type_code") in the manifest (v10, S5)
class AssetTypeIn(WriteDTO): code: str; name: str; service_interval_days: int                    # create
class AssetTypeUpdate(WriteDTO): code: str | None = None; name: str | None = None; service_interval_days: int | None = None
    # v10 (S9): the PATCH DTO, every field optional; only the fields sent apply
class AssetTypeOut(RecordOut): id: int; code: str; name: str; service_interval_days: int; active: bool   # v10 (S6)
class AssetTypeList(ListQuery[AssetType]): record = AssetType; default_sort = (SortKey("code"),)
class AssetTypeService(CommandService[AssetType, AssetTypeOut, AssetTypeIn, AssetTypeUpdate]):
    record = AssetType; read_permission = "assets.read"; write_permission = "assets.config"; list_query = AssetTypeList
# UI: <ConfigPage recordType="assets.asset_type" />
# A setting is not a record:
SettingDef("assets.default_interval_days", int, default=180, description_key="setting.default_interval")
```

### 5.4 A tree: Category

```python
class Category(Record, Hierarchical, IntKey, Audited, Versioned, Deactivatable, Base,
               record_type="assets.category", kind=RecordKind.MASTER, label="Category", title_field="name",
               read="assets.read", write="assets.config", tree={"label_field": "name"}):
    __tablename__ = "assets_category"
    name: Mapped[str] = mapped_column(String(100))
    # parent_id, path, depth, rank come from Hierarchical
class Asset(Record, Classified, ..., classified={"tree": "assets.category", "field": "category_id"},
            scoped={"access": {"assets.category": "category_id"}}): ...   # "child_of" filters and access by subtree, resolved in SQL
# v10 (S3): the assets manifest declares AccessField("assets.category", FieldKind.TREE, tree="assets.category")
# UI: <TreePage recordType="assets.category" />  · picker: <TreePicker recordType="assets.category" />
```

### 5.5 What each declaration gets for free

| Gets | Master (Contact) | Document (Request) | Config (AssetType) | Tree (Category) | Comes from |
|---|---|---|---|---|---|
| REST routes, operation IDs, Problem Details | ✔ | ✔ | ✔ | ✔ + `/move`, `/children` | `record_router`, capability routes |
| `/meta` (fields, actions, allowed, capabilities) | ✔ | ✔ | ✔ | ✔ | RecordType + FieldDef |
| List: search, filters, sort, group, totals, export, import | ✔ | ✔ (import off by default) | ✔ | ✔ tree table | `ListQuery` + FieldDef |
| Form: version check, unsaved guard, field errors, findings | ✔ | ✔ header + lines | ✔ dialog | ✔ | `FormPage`, `MasterDetailForm` |
| Record page with default tabs | ✔ | ✔ | – (config page) | ✔ | kind + capabilities |
| Request audit and entity history tab | ✔ | ✔ | ✔ | ✔ | `AuditScope`, `HistoryHook` |
| Permission checks + coverage guard + UI gates | ✔ | ✔ | ✔ | ✔ | `authorize`, `/app-config` |
| Data scope; parts and children follow the parent | ✔ (unit) | ✔ (owner unit) | usually all | ✔ (subtree) | `Scoped`, `DataFilter`, `RecordAccess` |
| Files tab, authorized download | ✔ (from build step B12) | ✔ | – | – | `Attachable` |
| Record events → notifications, webhooks | ✔ | ✔ | ✔ | ✔ + `NodeMoved` | `events`, `Notifier` |
| Number on create (or at `assign_on`), never reused | – | ✔ | – | – | `Sequenced` |
| Status actions, stepper, transition log | – | ✔ | – | – | `Stateful`, `TransitionLog` |
| Approval gate, work items, delegation, SoD | – | ✔ | – | – | `Approvals`, `WorkItems` |
| Lock while under approval and after, lines included | – | ✔ | – | – | `Lockable`, `ApprovalLock` |
| Header totals from lines | – | ✔ | – | – | `Totals` |
| Sensitive masking + audited reveal | ✔ (email) | ✔ | ✔ | ✔ | `FieldPolicy`; v9 (I4): reveal route and Reveal control; v10: in the MVP (pending owner decision §8 row 61) (§4.9.6) |
| Inactive rows hidden from pickers | ✔ | – | ✔ | ✔ | `Deactivatable` |
| Idempotent intake by external ID | ✔ (from build step B14) | – | – | – | `Sourced` |

## 6. Package and folder layout

```
repo/backend/
  platform/                               # the core; imports no module. Rank in brackets; every package has __init__.py
    _layers.py                            # the single rank table read by the guard test
    [0.1] kernel/      context actor clock time errors values money registry secrets config background
    [1.1] records/     module record_type kinds capability fields refs criteria defs protocols
    [2.1] data/        entity keys audited versioned lifecycle parts append_only sourced owned tree scoped uow hooks statement_filters integrity checks criteria_sql base placeholders constraint_codes time_guard
    [3.1] i18n/ · settings/ (defs store version features preferences) · events/ (events record_events handlers) · observability/ (logging redaction metrics)
    [3.2] auditing/ (models scope writer sink middleware security trigger) · history/ (models hook writer)
    [3.3] outbox/ (topics models relay worker retry) · inbox/ (models accept process) · jobs/ (defs models queue worker scheduler)
    [3.4] retention/   defs holds job partitions
    [4.1] identity/ (models status principal oidc sessions csrf provisioning invitations service_identity api_keys) · org/ (models memberships owner_units seeds access_fields)
    [4.2] access/      permissions grant_guard user_status authorize actor_resolver scope data_filter record_access grants delegation field_policy explain
    [5.1] workflow/    machine stateful transition_log sod protocols (EdgePolicy TransitionHook StateLock EdgeAuthority) edit_lock import_status
    [5.2] numbering/ (series counters service sequenced hook) · work/ (models service claim close_hook events grant)
    [5.3] documents/ (lockable totals postable reversible revisioned flow exceptions) · approval/ (defs models resolvers policy hook lock service reresolve)
    [6.1] query/       spec filters list_query page cursor count
    [6.2] services/    base query_service command_service write_dto flow idempotency
    [6.3] actions/     action runner bulk catalog from_machine
    [7.1] templates/ (defs sandbox renderer formatting pdf print_formats) · files/ (models storage scanner attachable service download retention) · search/ (searchable global)
    [7.2] integration/ (connection secrets checkpoint gate http signing webhooks_in webhooks_out)
    [7.3] notify/ (defs models notifier recipients preferences digest channels/)
    [7.4] exchange/ (importer exporter formula_safety) · reports/ (defs schedules metrics printer)
    [7.5] collaboration/  timeline comments followers
    [8.1] http/        problems handlers deps pipeline owner wire transport client_address limits record_router meta app_config health auth_routes
    [8.2] <any package>/api.py            # admin and feature routers
    [8.3] bootstrap/   install catalog refusals hardening report cli openapi processes
  modules/<module>/                       # __init__ exports MODULE; models schemas services permissions api migrations/
  migrations/                             # Alembic env; one version chain; platform tables first
                                          # v10 (P16): version_locations = migrations/versions plus every modules/<module>/migrations;
                                          # a module's first revision depends on the platform head, so the chain stays one line
  tests/architecture/                     # layer guard, registration guards, hook sequence, DTO ⊆ FieldDef, time guard
  tests/install/                          # v10 (P16): "the crm module installs"; refusals/ fixtures for the codes of installed packages
  tests/contract/                         # HTTP contract tests (401/403/404/409/422, pipeline, headers)
repo/frontend/src/
  platform/layers.json                    # generated from _layers.py
  platform/[9.1] ui/       tokens.css primitives/ (button, input, dialog, …) markdown (the one sanitized HTML renderer)
  platform/[9.2a] api/     generated/ (SDK and metadata types, never edited) transport record-client errors session-hooks   # v9 (I12); v10 (C19)
  platform/[9.2b] session/ (auth, actor, permissions, features, broadcast, query-keys) · i18n/ (catalog, icu, zones, numbers, money)
  platform/[9.3] records/  use-record-type field-renderers/ forms/ (use-record-form, findings, stale-review) tables/ actions/ reveal/
  platform/[9.4] pages/    list-page record-page form-page config-page tree-page admin/
  platform/[9.5] shell/    app-shell nav route-guard error-boundary notification-center session-expired-dialog
  __canary__/              type-error.ts (outside the normal include; the type gate's negative control, §4.9.12)
  modules/<module>/        index.ts (routes, nav, record pages) components/
```

**Public-API rule.** Outside a package, import only from its `__init__.py` (which declares `__all__`; anything else is private) or `index.ts`. A module exports only `MODULE` and its public service functions (FND-06); other modules reach it through that export or through events. Generated SDK files are never edited by hand. The architecture tests and the ESLint boundaries rule enforce this; a deep import fails CI. v8 (M1): the one exemption is `bootstrap`, which imports each package's `api` submodule directly (§3).

**Naming.** Tables carry their module prefix (platform tables `platform_`); permission, setting, series and event keys are `<module>.<name>`.

## 7. Minimum viable core and build sequence

### 7.1 The minimum viable core (P0 only)

**Goal.** One reference vertical slice, the `Contact` master, works end to end (DEV-06, gate G1): sign in (the first administrator by `create-admin`, others by invite link), list/search/paging, create and edit with validation and findings, deactivate and reactivate, permissions enforced, the email masked for everyone and revealed by a holder of its reveal permission (pending owner decision §8 row 61), audit visible, generated client, UI built from `/meta`. The `crm` module below is that slice's manifest (v10, P1).

| Layer | Smallest P0 set |
|---|---|
| L0 | `ExecutionContext`, `Origin`, `Actor`, `Clock`, `Locale`, `to_instant`/`start_of_day`, error family, `Severity`/`Finding`, `Money`/`Quantity`/`Currency`/`quantize`, `Registry`, `SecretRef` (v10, C11/P6), `PlatformConfig`, `spawn`; v8: `ActorKind.ANONYMOUS`, `environment` required, `trusted_proxies`, `http` limits |
| L1 | `Module`, `Record`, `RecordType`, `RecordKind` (MASTER, CONFIG, PART, LOG enforced), `Capability`, `FieldDef`, `fields_of`, `RecordRef`, `Definition` (with `validate`, v8), protocols `CatalogView`/`UowView`/`SessionHook`/`RouteSpec`/`NavItem` (`permission: str | None`)/`SeedContributor`/`StatementFilter`, `AuditEntry`; v10: `Condition` and `Criteria` for list filters (P2), `Module.services` and `__fields__` (P1), `FieldDef.reveal` (C13) |
| L2 | `make_base` (naming convention, timestamptz map), `Entity`, `IntKey`, `UuidKey`, `Audited`, `Versioned`, `Deactivatable`, `PartOf`, `AppendOnly`, `Scoped` (declaration and install checks; Contact is Scoped), `Hierarchical` (columns and path only, for `OrgUnit`), `UnitOfWork` (commit algorithm, savepoints, statement filters, `integrity()`) + factory, `Check`, `ConstraintCodes`, time guard; v10: `PartitionedKey` (P4), `ConstraintCode` (S5), `compile_criteria` + `admits` for list filters with the NULL rule and its property test, `PlaceholderDef` with `{today}` only (P2) |
| L3 | `configure_logging` + `RedactionFilter`; `AuditLog` + `AuditScope` + `AuditWriter` + middleware, `AuditSink`, `SecurityEvent`, evidence trigger and monthly partitions (primary key (id, created_at), N months created ahead by `migrate`; v10 P4), built-in `RetentionClass("keep_forever")`, `FeatureDef` + config-driven `Features` with no admin UI (v10 P3; pending owner decision §8 row 64), `SettingDef` (app scope) + `Settings` (version row, `effective()`, audited set), `MessageCatalog` (ICU, English) |
| L4 | `User` with the single `UserStatus` machine and `UserStatusChange` (v10 C17), `ExternalIdentity`, `Provisioning.invite` with `Invitation` and the one-time invite link (v10 P5; pending owner decision §8 row 62), `UserSession` + `Sessions` (rotation, idle/absolute expiry, logout, revoke on status change) + `Csrf`, `Role`, `UserRole`, `RolePermission`, `Principal` (OIDC), `PermissionDef`, `PermissionStore.sync`, `GrantGuard` (escalation + last administrator), `authorize`, `EffectivePermissions`, `RecordAccess.require` (404/403 contract) and `check_post_image` (v10 P9) with the trivial "all" policy, `DataFilter` as a `StatementFilter` (fail-closed detection), `AccessField` declarations with the platform `unit` field from org (v10 P1), `OrgUnit` as the read-only record type `org.unit` with `OrgRootSeed` and a flat unit picker (v10 P11; tree page, move and memberships in build step B4), `FieldPolicy.mask`, `may_query` and `reveal` (masked `null` + `_masked`, the reveal route and its limit; v10 P10; pending owner decision §8 row 61), SecurityEvents `login_succeeded`/`login_failed`/`logout`/`user_status_changed`/`role_changed` (v4; pending owner decision §8 row 32) |
| L5 | none |
| L6 | `QuerySpec` (offset paging only: key tie-breaker, NULLS LAST, `page × size ≤ max_offset`), `FilterRule` = `Condition` with the per-kind operator allowlist, `q` escaping and limits, statement timeout, `queryable()` (ListUse ∧ `may_query`), exact capped count, `Page`, `ListQuery` (`loads`, batched REF labels), `Service`, `RecordOut` (`warnings[]`), `QueryService`, `CommandService` (written command flow, `WriteDTO` `extra="forbid"`, PATCH by `model_fields_set`, version required, `deactivate` and `reactivate`), `Ack` + `bind_digest`, the L6 error codes; an idempotency key → 422 `idempotency.unsupported` until build step B6 (v6); v10: the canonical body and `request_hash` for the create ack target (P8), `_allowed` = `authorize` ∧ the trivial scope ∧ the `active` flag with an empty `/meta` action list (P7), `deactivate` on an inactive row → 409 `record.not_active` (P15) |
| L7 | none |
| L8 | `ProblemDetails` + `FieldError` + the full handler table (v8), `record_router` (`/api/v1`, typed converters, `-` segment, one route per action, reserved body keys, `POST /{id}/delete`), the request pipeline and `owned_uow` (shielded commit before the response), transport (cookies, `Origin` check, `no-store`, CSP; HSTS is P1), `ClientAddress` with `trusted_proxies`, body caps and timeouts, security limits for login, `/meta` and `/app-config` with ETag, health with readiness checks, `install` + `Catalog` + refusal-code table + production hardening, route classes with the `ANONYMOUS` actor, sign-in routes (`return_to` checked, POST logout), CSRF middleware, docs policy, the invite route (v10 P5), the reveal route with its limit (v10, pending owner decision §8 row 61), CLI (`migrate` with `--check` and `--partitions`, `seed`, `create-admin`, `export-openapi`, `export-messages`); `web` process only; v9: ETag with the actor id and preferences version, `/app-config` with `business_zone` and the currency registry, the declared `/meta` model |
| L9 | tokens + primitives (no injected `<style>`), generated client + metadata types, `send` (CSRF, dispatch by code, retry policy, 401 with loop guard, `fetch` ban), `recordClient`, session (actor-rooted query keys, `BroadcastChannel`, `SessionExpiredDialog`), i18n (catalog, ICU, zones, money and numbers), `useRecordType`, `fieldRenderers`, `useRecordForm` (write rules of §4.9.5), `ListPage` (URL state, offset paging with the cap message), `FormPage`/`FormDialog`, `RecordPage` (Details tab, deactivate and reactivate, the Reveal control; pending owner decision §8 row 61), `ConfigPage`, `FindingsDialog`, `registerSessionHooks` with query keys in `session` (v10 C19), `AppShell`, nav, `RouteGuard`, error boundary and the code table of §4.9.9; admin pages for users, roles, settings and the audit log (with the offset-cap message, v9 M7); jsx-a11y, the type gate with its canary, SDK drift (v9) |
| Tests | layer guard, registration guards, `install()` twice in one process, real-PostgreSQL migration and rollback tests, 401/403/404/409 (stale version)/422 contract tests, no input echo in 422, savepoint rollback truncates every items list and cursor, a non-list item refused, every 403 leaves one `denied` AuditLog row and a privileged 403 one `SecurityEvent` row, concealed-404 contract (missing and concealed give identical bodies minus `correlation_id`, using a test `ScopePolicy`), readable-but-not-writable → 403, escalation refused, last administrator kept on every path, a status change revokes sessions, unsafe method without CSRF token → 403, logout revokes the session, `create-admin` idempotent, a rolled-back write leaves one failed `AuditLog` row, DELETE on an evidence table refused without the purge flag, every code has an `en` entry, poisoned UoW after a flush error, time cases (DST gap and fold in `to_instant`, a date filter across a DST day, naive column refused, naive input → 422), L6 contracts (v6): `q`, filter and sort on a masked field without reveal leak nothing (422, or no match through `q`), a PERSONAL `default_sort` refused at install, PATCH applies only fields set and `null` clears, unknown key → 422, Versioned write without version → 422, stable paging over equal sort values and NULLs, `page` + `after` → 422, offset beyond the cap → 422, `%` and `_` in `q` matched literally, count capped and never estimated, command flow sequence (an actor who may not write gets 404/403, never findings), an ack bound to another record or version is ignored, `reactivate` round trip, a key before B6 → 422, OpenAPI drift check, L8 contracts (v8): every install refusal code of the installed packages (v10 P14) has a fixture that fails install with exactly that code, a DTO field starting with `_` refused at install, a CONFIRM ack sent as `_acks` over HTTP completes a Contact PATCH and a stale or foreign ack does not, `_acks`/`_reason`/`version` never reach the DTO, duplicate JSON keys → 422, a natural key `meta` stays reachable, a duplicate route refused at install, 404/405/401 are Problem Details, a commit-time failure never answers 2xx, a cancelled request during commit still commits once, `field.ref_invalid` identical for missing and hidden targets, `return_to` to another origin replaced by `/`, `GET /auth/logout` → 405, `/api` responses `no-store`, `/meta` 304 on a matching ETag, a spoofed `X-Forwarded-For` from an untrusted peer ignored, prod hardening refusals, feature off → 404 before `authorize` with no `denied` row, `migrate --check` (empty `alembic check`, readiness 503 below head), `/app-config` for a second actor with equal permissions never 304 (v9), L9 contracts (v9): Vitest (TST-05) for renderers, every write rule (dirty only, `null` only where nullable, nothing masked sent (v10), `version` sent, stale review keeps edits, findings resend, no BLOCK ack, one request per double click), the transport (one 403 request, retry only 503/`request.retry` with the same key, 401 once with the loop guard, dirty-form dialog), `RouteGuard` and error states; type-gate canary fails then the build passes; Playwright under the production CSP with axe: sign-in + Contact CRUD + an edit by a user without reveal + denied access + an actor change in a second tab forces a reload; v10 (P2, P4, P5, P9, P15, row 61): "the crm module installs" is the first test; a Hypothesis property test that `compile_criteria` and `admits` agree over generated rows with NULLs; partitions exist N months ahead and readiness checks only installed evidence tables; an invite link binds (issuer, subject) once, a second use and an expired link → 401; a masked field is `null` and named in `_masked` for every reader, the permission holder included; reveal: 403 `field.reveal_denied` without the permission, 429 over the limit, one AuditLog row per reveal; deactivating an inactive row → 409 `record.not_active`; and the 12 tests the buildability review found missing: (1) server-side 422 `field.mask_token` for a body carrying `_masked`, (2) post-image 403 `scope.write_out_of_scope` with rollback under the test `ScopePolicy`, (3) a create CONFIRM whose `_acks` are bound to the request hash, (4) session id rotated at login, idle expiry and absolute expiry → 401, (5) a foreign `Origin` on an unsafe method → 403 `auth.csrf`, (6) the `login_failed` limit → 429, (7) `/meta` of an unreadable type gives the same bytes as an unknown type, (8) `/app-config` lists only readable types, (9) a successful write leaves exactly one success AuditLog row carrying the ack digests, (10) `{"name": null}` → 422 `field.required`, (11) concealed 404 on PATCH, deactivate and reactivate, not only on GET, (12) the `index.html` headers test; Playwright: a holder of the reveal permission reveals the email |

**The MVP `crm` module** (v10, P1; pending owner decisions §8 rows 61, 65, 66 and 67). The complete manifest of the G1 slice; it must install with only the §7.1 pieces, and "the crm module installs" is the first test (§7.3).

```python
# modules/crm/__init__.py exports MODULE. Contact without Sourced and Attachable (pending owner decision §8 row 65):
# Attachable returns in build step B12, Sourced in build step B14 (§5.1).
class ContactType(Record, IntKey, Audited, Deactivatable, Base,
                  record_type="crm.contact_type", kind=RecordKind.CONFIG, label="Contact type", title_field="name",
                  read="crm.contact.read", write="crm.config"):
    __tablename__ = "crm_contact_type"
    code: Mapped[str] = mapped_column(String(20), unique=True); name: Mapped[str] = mapped_column(String(100))

class Contact(Record, Scoped, IntKey, Audited, Versioned, Deactivatable, Base,
              record_type="crm.contact", kind=RecordKind.MASTER, label="Contact", title_field="name",
              read="crm.contact.read", write="crm.contact.manage",
              scoped={"access": {"unit": "unit_id"}}):          # "unit": the platform access field contributed by org (§4.4)
    __tablename__ = "crm_contact"
    __table_args__ = (
        Index("ix_crm_contact_name_trgm", "name", postgresql_using="gin",
              postgresql_ops={"name": "gin_trgm_ops"}),         # q on name only (pending owner decision §8 row 66)
        Index("ix_crm_contact_email_lower", text("lower(email)")),   # the UniqueEmail probe
    )
    name: Mapped[str] = mapped_column(String(200))
    email: Mapped[str | None] = mapped_column(String(320)); phone: Mapped[str | None] = mapped_column(String(50))
    type_id: Mapped[int] = mapped_column(ForeignKey("crm_contact_type.id"), index=True)
    unit_id: Mapped[int] = mapped_column(ForeignKey("platform_org_unit.id"), index=True)   # node id; the tree is resolved in SQL

Contact.__fields__ = fields_of(Contact, overrides={      # fields_of(model: type), called once the class is mapped (§4.1)
    "name": FieldDef("name", FieldKind.TEXT, list=ListUse(search=True)),
    "email": FieldDef("email", FieldKind.EMAIL, sensitivity=Sensitivity.PERSONAL, reveal="crm.contact.email.reveal"),
        # masked for every actor (§8 row 60); not in q; filter and sort only where may_query (the reveal permission)
    "type_id": FieldDef("type_id", FieldKind.REF, ref="crm.contact_type", list=ListUse(group=True)),
    "unit_id": FieldDef("unit_id", FieldKind.TREE, ref="org.unit", access=True),   # flat unit picker until build step B4
})

class ContactCreate(WriteDTO):  name: str; type_id: int; unit_id: int; email: str | None = None; phone: str | None = None
class ContactUpdate(WriteDTO):                          # PATCH; extra="forbid"; only the fields sent apply
    name: str | None = None; email: str | None = None; phone: str | None = None; type_id: int | None = None; unit_id: int | None = None
    # {"phone": null} clears phone; {"name": null} → 422 field.required (NOT NULL); a unit change passes the post-image check;
    # version travels beside the DTO; version and Audited columns may not be declared (install)
class ContactOut(RecordOut):    id: int; version: int; name: str; email: str | None; phone: str | None; type_id: int; unit_id: int; active: bool
    # RecordOut adds _allowed, _masked and warnings; email is null and named in _masked for every reader (pending §8 row 61)
class ContactTypeIn(WriteDTO):     code: str; name: str
class ContactTypeUpdate(WriteDTO): code: str | None = None; name: str | None = None
class ContactTypeOut(RecordOut):   id: int; code: str; name: str; active: bool

class UniqueEmail:                                      # a Check (§4.2) with a code only: no record id, title or count (§4.4)
    code = "crm.contact.email_in_use"
    def __init__(self, severity: Severity) -> None: self.severity = severity
    async def __call__(self, uow, entity, change) -> Finding | None:
        email = change.get("email")
        if not email:
            return None
        stmt = select(Contact.id).where(func.lower(Contact.email) == email.lower())
        if entity.id is not None:
            stmt = stmt.where(Contact.id != entity.id)
        taken = await uow.integrity("crm.unique_email").exists(stmt)    # sees every unit; returns no rows
        return Finding(self.code, self.severity, {}, field="email") if taken else None
    # accepted disclosure: it tells the actor that the address they typed is in use (pending owner decision §8 row 67)

class ContactList(ListQuery[Contact]):         record = Contact; default_sort = (SortKey("name"),)
class ContactTypeList(ListQuery[ContactType]): record = ContactType; default_sort = (SortKey("code"),)
class ContactService(CommandService[Contact, ContactOut, ContactCreate, ContactUpdate]):
    record = Contact; read_permission = "crm.contact.read"; write_permission = "crm.contact.manage"; list_query = ContactList
    checks = (UniqueEmail(Severity.CONFIRM),)           # its CONFIRM is acked per record and version (v6, I4)
class ContactTypeService(CommandService[ContactType, ContactTypeOut, ContactTypeIn, ContactTypeUpdate]):
    record = ContactType; read_permission = "crm.contact.read"; write_permission = "crm.config"; list_query = ContactTypeList
class DefaultContactType(SeedContributor): key = "crm.contact_type.default"   # creates type "general" when none exists

MODULE = Module(name="crm", version="1",
    records=(ContactType, Contact),
    services=(ContactTypeService, ContactService),
    definitions=(
        PermissionDef("crm.contact.read", "perm.crm.contact.read", group="crm"),
        PermissionDef("crm.contact.manage", "perm.crm.contact.manage", group="crm", parent="crm.contact.read"),
        PermissionDef("crm.contact.email.reveal", "perm.crm.contact.email.reveal", group="crm", parent="crm.contact.read"),
        PermissionDef("crm.config", "perm.crm.config", group="config"),          # CONFIG write key in the config group
        ConstraintCode("crm.contact_type.code_taken", "uq_crm_contact_type_code"),
    ),
    seeds=(DefaultContactType(),),
    nav=(NavItem("crm.contacts", "nav.crm.contacts", "/crm/contacts", 10, permission="crm.contact.read"),
         NavItem("crm.contact_types", "nav.crm.contact_types", "/crm/contact-types", 90, permission="crm.config")),
)
# Readers and writers of Contact also need org.unit.read for the unit picker; the seed grants it to the system administrator role.
```

### 7.2 Build sequence after the core

Bottom layer first. Each step ships with a reference use in an example module, paired allow/deny tests and an install-report update.

v10 (P13). *Example modules.* `crm` (§7.1) from the MVP; `assets` (§5.3, §5.4) from build step B4 (`AssetType`, `Category`, `Asset`); `svc` (§5.2) from build step B6a with `Stateful` only, gaining each capability in the step that builds it (`Owned` B5b, `Sequenced`, `Lockable` and `Totals` B7, work B8, the gate B9, `Attachable` B12, its notification B13), so its full §5.2 declaration installs from build step B13. *Done criterion* for every step and sub-step: the named contract tests in the last column pass, a reference record that uses the step's pieces installs, and the install-report diff shows exactly the step's additions. v10 (P12) fixes the step sequence: History keyset in B1, `AccessActorResolver` in B2, the Inbox admin page in B15, DOCUMENT enabled in B7, `Sourced` in B14, `SoftDeletable` in B12, HSTS in B2, `/metrics` only in B2.

| Step | Layer | Adds | Unlocks | Done when (named contract tests) |
|---|---|---|---|---|
| B1 | L3 | `ChangeSet` (`PartitionedKey`, trigger, partitions) + `HistoryHook` + `HistoryWriter`, History tab with its own fixed keyset on (created_at desc, id) (v10 P12) | entity history (AUD-09); `Versioned` moved to the core in v2 | one ChangeSet per record per UoW; SECRET never stored; PERSONAL masked in history reads; history of a concealed parent → 404; readiness checks the ChangeSet trigger |
| B2 | L3/L4 | events (record events, `NodeMoved`, `AccessChanged`, handlers, subscriptions), `OutboxTopic`, `Outbox` + relay + worker, `AccessActorResolver` (moved from B3, v10 P12), metrics on the internal `/metrics` listener (the only step that adds it, v10 C6), Outbox admin page (filter, detail, replay); the `worker` process and its lifespan drain (v8, §8 row 52); HSTS in prod (SEC-07, v10 P12) | decoupled side effects (INT-09) | savepoint rollback discards events; a failed permission re-check is terminal `not_permitted`; replay keeps the id, needs `platform.outbox.replay` and is audited; `/metrics` unreachable through the app routes; HSTS only in prod |
| B3 | L3 | `JobDef`, `JobQueue`, `ScheduleDef`, `QueueDef`, `ScheduleState`, worker, retention job (also extends the evidence partitions daily), Jobs admin page (cancel, retry); the `scheduler` process, `JobWorker.shutdown` in the `worker` lifespan (v8) | durable work (JOB-01..09) | single flight; two concurrent schedule ticks insert one job; an inactive initiator → terminal `job.actor_inactive`; purge skips a held row |
| B4 | L4 | `OrgUnit` tree operations (move, deactivate with `move_to`) and write routes for `org.unit`, `Membership` (one primary), `OrgOwnerUnits`, `Hierarchical` move/`Classified`, `TreePage` and `TreePicker` (replacing the flat unit picker); `assets` | trees and org structure (ORG-01..05/07) | cycle refused; `"12.5"` never matches `"12.57"`; `org.unit_in_use`; one primary membership at a time; `NodeMoved` emitted |
| B5a | L4 | `AccessRule` (persisted), `DepthPreset`, `RuleScopePolicy` (combination formula) | scope rules (AUT-09) | the truth table rows 1–14; SQL `scope` equals the brute-force formula in the property test; NULL never matches |
| B5b | L4 | full `DataFilter` (Core FROM inspection, `text()` refusal, export action), `Owned` with `OwnerUnitResolver` stamping, `{me}`/`{my_units}`/`{my_unit_tree}` placeholders, the post-image check under `RuleScopePolicy` | row-level access on every statement (DAT-13) | Core and `text()` statements fail closed; owner reassignment and unit move → 403 with rollback; `owned.no_primary_unit` |
| B5c | L4/L6 | `visible_ids`, `allowed_columns` (`_allowed` from the rules), `GrantContributor` | children and per-row actions | `_allowed` equals `may()` for every row; a child of a concealed parent → 404 |
| B6a | L5 | `StateMachine`, `Edge` (permission required), `Stateful`, `TransitionLog` (create row, idempotency key), `EdgePolicy`/`TransitionHook`/`StateLock` + `EditLockHook`, `import_status`; `svc` with `Stateful` only | lifecycle (WFL-01/03) | direct status write refused; non-initial create → `workflow.initial_state`; terminal state with an edge refused at install; a TransitionLog replay still checks `edge.permission` and `require(read)` (C23) |
| B6b | L6 | `actions` (6.3: `Action` with `target`, `applies` Criteria and versions, single-record `ActionRunner`, `ActionCatalog`, `actions_from_machine`), `/meta` actions, `ActionBar` edges | edge and record actions | `applies` re-checked at run (`action.not_applicable`); edge actions pass `expected_version`; `/meta` lists only the actor's actions |
| B6c | L6/L8/L9 | `Idempotency` + `IdempotencyRecord` (moved from B11 in v5; 24 h retention) with the `Idempotency-Key` header (the canonical body exists since the MVP, v10 P8), bound acks over HTTP for edges and actions; the client's per-intent key and keyed write retries (v9, §4.9.2) | retry-safe writes and edges (API-14) | same key and body → replay with a fresh `get()` after re-authorization; other body → `idempotency.key_reused`; concurrent → `idempotency.in_progress`; a failed request leaves no row |
| B7 | L5 | `NumberSeries`, `NumberCounter`, `NumberService`, `Sequenced`; `Lockable` (per machine, PART lock, `unlock_edge`); `Totals` | DOCUMENT kind enabled (moved from B6, v10 P12), numbered, locked and totalled documents | NO_REUSE never reuses after a rollback; `reset` without its date tokens refused; PART edit under lock refused; totals recomputed before the root bump |
| B8 | L5 | `WorkItem` (state-bound, one-assignee CHECK), `WorkItems` (claim), `WorkCloseHook`, `WorkItemOpened`/`WorkItemClosed`, `AssigneeGrant`, `WorkQueuePage` (joined with `visible_ids`; claim contract and paused polling, v9) | human work queues (WFL-04) | two claims → one winner, the other `work.already_claimed`; the queue hides 404 records; an item closes when its state is left |
| B9 | L5 | `ApprovalGate` (four edges, `approval.pending`), definitions, instances (rounds, version), decisions, resolvers (`UnitHead`), holder re-resolution job, `approval.no_approver` item, `SoD` (workflow 5.1), `Delegation(approvals)` (persisted, L4), Approval tab (decide with `expected_version`, comment rule, refetch; v9); P1 scope per §8 row 36 | approvals (WFL-02/05, AUT-11/13) | a gated edge outside `decide` → `approval.pending`; a former holder cannot approve; no holder → admin item, never auto-pass; SoD compares `on_behalf_of` |
| B10 | L5 | `FlowRule`, `DocumentLink`, `DocumentFlow`, Related tab | document chains | a link shows only when both ends are visible; `open_amount` counted under the source lock |
| B11 | L6 | `ActionRunner` bulk and list targets (`per_record` savepoints, `atomic`, inline cap 500, job above with chunked commits, select all re-evaluated at run; v6), generic `ListQuery` keyset paging (key tie-breaker, NULLS LAST, spec-hash cursor); L9 bulk bar contract and keyset paging in `ListPage` (v9, §4.9.7, §4.9.13) | bulk commands and select all (DAT-14, API-15/16, CRUD-08) | per-record outcomes; `atomic` over the cap → `action.too_many`; select all re-evaluated as the actor; keyset stable over equal values and NULLs |
| B12 | L7/L2 | `FileObject` (sniffed type, `owner_ref`, refcount), storage, `Scanner` (prod guard) + scan job, `Files.download` (fixed headers, owner-only owned files), `Attachable` (Contact and `svc` gain it), Files tab, `FileStoreTarget` + retention + legal hold (v7); `SoftDeletable` with its restore and purge clock (v10 P12) | files (FIL-01..07, AUD-10), archive and restore (DAT-12) | type mismatch → 422; only `ready` files served; an owned file → 404 `record.not_found` for anyone else; bytes deleted only at refcount zero; soft-deleted rows hidden and restorable |
| B13 | L7 | `TemplateDef` + sandboxed `Renderer` (formatting functions, PDF fetch allowlist), integration core (`Connection`, `OutboundGate`, `OutboundHttp`; `SecretRef` is in L0 since v10; moved from B15 in v7, I1), `NotificationType` (refs-only params, `data` loader), `RecipientResolver`, `Recipients.permitted`, `Notifier` fan-out, `Delivery` (unique key, Message-ID), `NotificationPreference`, digest job, email channel with the environment guard (Mailpit in dev and test); external types (§8 row 44); invite links by email | notifications (NTF-01..03, NTF-06) | output rendered as the recipient; a failed `permitted` → `not_permitted` Delivery; nothing real sent outside prod; a duplicate send stopped by the unique key |
| B14 | L7/L2 | `Importer` (through `CommandService`; caps, safe parsers, owner-only `ImportReport`, single-flight commit), `Exporter` (`action="export"`, audit row, row caps, formula safety), `Sourced` with `upsert` (Contact gains it; v10 P12, pending owner decision §8 row 65), `ReportDef` and `MetricDef` under `DataFilter` (global metrics by permission), `PrintFormat` + `Printer` (export scope, pinned per reader), `ImportWizard`, `ReportRunner`, `DashboardPage` (v7) | data exchange, intake by external id and reports (REP-01..05, DAT-04) | rows written through `CommandService` with per-row findings; formula-safe export; an upsert on a hidden key → `import.key_conflict`; unique (system, external id) |
| B15 | L3/L4/L7/L8 | `Checkpoint`, `Inbox` (`accept`, processing job) and the Inbox admin page (moved from B3, v10 C5), `Signer`, `WebhookIn` on the signature-authenticated route class (v7, I13), `allow_private` with its SecurityEvent, `ServiceIdentity` + `ApiKey` (rotation overlap, invalid-key rate limit counted over `api_key_invalid` rows, per-key-prefix proxy rate, prod pepper check; v8); session list and revoke page (IAM-12) | integrations (INT-01..13, AUT-10, IAM-12, SEC-08, SEC-09) | a duplicate message gives one row; bad signature and unknown connection → the same 401; two-key rotation overlap; invalid-key limit → 429 |
| B16 | L3/L9 | translations and language switching (catalog files per locale, v9), user preferences (`UserPreference`; table layouts re-validated at load, v6; zone and density, the preferences version in the ETag, v9), dark mode | LOC-03..05, CFG-07, UIX-13 | a dropped layout field → `query.field_dropped`; the ETag changes with the preferences version |
| B17 | P2 set | `Postable`/`Reversible`/`Revisioned`, `ExceptionQueue`, `ResourceGrant`, `Explain`, in-app center, comments/followers, tags, search (NORMAL fields only, v7), saved views (re-validated at load, v6), stored feature switches and their admin UI (config-driven `Features` since the MVP; pending owner decision §8 row 64), outbound webhooks (thin events, delivery log; P2 by deliberate deviation, §8 row 48), DB-editable `Template` with preview (§8 row 42), `ReportSchedule` (§8 row 45), visual regression (TST-13, UIX-15; §8 row 59) | when a second real module needs each one (PRD "validate in two modules") | per item, its own contract tests when built |

### 7.3 Build plan (v10)

**Milestones** inside the MVP (internal; G1 is met at M4).

| Milestone | Scope | Done when |
|---|---|---|
| M0 | kernel, data, UoW, migrations: L0; L2 with the UoW, statement filters and integrity reads; `make_base`; the Alembic chain; evidence partitions | the UoW spike tests below; poisoned UoW; savepoint truncation; `migrate --check` on an empty database |
| M1 | `install()` with Contact installing headless: L1; install steps 1–5 and 9; the validator registry; the refusal codes of the installed packages; the `crm` manifest | "the crm module installs"; refusal fixtures; `install()` twice in one process; the criteria property test |
| M2 | identity, OIDC, `create-admin`: the L3 audit and security set; the L4 MVP set; sign-in and invite routes | session rotation and expiry; CSRF; last administrator; escalation; invite binding; `create-admin` idempotent |
| M3 | L6 + HTTP contract tests: L6; the L8 pipeline, handlers, `owned_uow`, `/meta`, `/app-config`, the reveal route | the HTTP contract tests of §7.1 |
| M4 | UI + Playwright: the L9 MVP set | Vitest; Playwright under the production CSP with axe; the type gate with its canary |

**Week-1 spikes.**

1. *UoW + statement filter* on async SQLAlchemy with asyncpg, two tables: the filter applies to ORM, Core, `selectinload` and count subqueries; `text()` is refused and integrity reads skip the filter; a savepoint rollback truncates items and cursors; the UoW is poisoned after a flush error; a commit shielded from cancellation in `owned_uow` commits once.
2. *Criteria compiler + Hypothesis*: `compile_criteria` and `admits` with the NULL rule and a brute-force property test, inside the MVP, so build step B5a only adds `RuleScopePolicy` and its truth table.
3. *Install validator registry*: one validator per capability and definition (about 60 codes), each code's fixture added in the step that introduces it; "the crm module installs" is the first test.
4. *CSP under Radix*: Playwright against a build served with the production headers on day 1, covering the dialog scroll lock (react-remove-scroll) and the toast primitive, since §8 row 58 forbids `'unsafe-inline'`.

**Size** (rough, production code; tests about 1×). L0 0.8k · L1 1k · L2 2.5k · L3 1.5k · L4 2.5k · L6 2k · L8 3.5k lines of Python · L9 6–8k lines of TypeScript: about 20k lines plus 15k lines of tests for the MVP.

**Environment.**

- PostgreSQL 15 or later. Extensions: `pg_trgm` for the trigram index on `crm_contact.name` (pending owner decision §8 row 66); `btree_gist` from build step B4 (the membership exclusion constraint); `ltree` optional (text-path fallback, §8 row 4).
- OIDC in dev and test (pending owner decision §8 row 63): a containerised mock OIDC server with fixed subjects for Playwright and `create-admin`, and a pytest fake-IdP fixture for unit and contract tests; a real IdP in UAT. A mock issuer is refused in prod (`config.prod_dev_issuer`).
- Mail: none until build step B13 (the invite link is shown, not sent); from build step B13, Mailpit as the SMTP sink in dev and test, under the environment guard (§4.7).
- Tests run in a disposable compose stack with their own database, created per run; never with the host environment's configuration or database.

## 8. Open design questions

**Design questions (rows 1–14).** Decided: as recommended (v10, C26).

| # | Question | Recommendation |
|---|---|---|
| 1 | Which key does the scaffold suggest by default, given that keys stay per entity? | `IntKey` (bigint identity) for MASTER, CONFIG, PART, ENTRY and LOG. `UuidKey` (UUIDv7) for DOCUMENTs created offline or exposed outside. Natural keys only for small CONFIG code tables. |
| 2 | Browser session strategy: server-side session (BFF) or bearer tokens in the SPA? | A server-side session after the OIDC code flow: an HttpOnly cookie plus CSRF protection on writes (IAM-08, SEC-04). Bearer tokens only for service identities. Designed in §4.4 (v4, B2): `UserSession`, id rotation at login, idle and absolute expiry, header CSRF token, logout, revoke on status change. |
| 3 | Data scope enforcement: a session-level ORM filter only, or also PostgreSQL row-level security? | The session filter (fail-closed on Scoped types) plus scope checks for get, write and bulk compiled into the same SQL (§4.4; the Python `admits()` is a pre-flush hint only). RLS only for a high-assurance path later, because it doubles rule maintenance. |
| 4 | Tree storage: ltree, a materialized text path, or a closure table? | `parent_id` as the truth, plus a path of ids. Use ltree with GiST (`<@`) where the extension is allowed; otherwise a text path `COLLATE "C"` under a plain btree, queried as `path = :p OR (path >= :p || '.' AND path < :p || '/')` (v4, I11: `LIKE :param` with `text_pattern_ops` loses the index under generic plans, and an undelimited prefix makes `12.5` match `12.57`). Scoped rows store node ids, not paths (§8 row 25). Hide the choice behind `Hierarchical`. No closure table. |
| 5 | Default gap policy for number series? | `NO_REUSE` (a counter row). `GAPLESS` only where a regulation requires it, and then assigned at post. `GAPS_ALLOWED` (a DB sequence) for high-volume internal numbers. |
| 6 | Durable jobs: a PostgreSQL queue or an external broker? | PostgreSQL (`SKIP LOCKED`, leases, a unique partial index for single flight) until measured load says otherwise (NFR-15, JOB-12). |
| 7 | Entity history storage: one platform table or a table per module? | One `platform_change_set` table keyed by `record_type`, partitioned by month, with a retention class. A per-module table only for a high-volume type. |
| 8 | How far does FieldDef inference go? | Infer kind, length, enum and required from the mapped columns, with explicit overrides. DTOs stay hand-written, and a guard checks DTO ⊆ FieldDefs. No generated writable schemas. |
| 9 | Approval definitions: code only, or code plus data? | The graph lives in code: steps, rules and SoD. Data overrides cover approvers, thresholds and due times, are edited on a settings page, and are versioned. No designer (WFL-08). |
| 10 | Should a REASON-acknowledged finding also open a work item for a reviewer? | No by default; the acknowledgement goes to the audit log. A check can opt in with `review_kind=...` when a second look is a business rule. |
| 11 | Real-time updates now? | No. Use polling with query invalidation (NTF-07). Add SSE only with a ticket-based authentication design and one listener connection per process (NTF-08). |
| 12 | Custom fields (`Extensible`): build early? | Not before a confirmed need. When built: JSONB with declared, typed `ExtraFieldDef`s that flow into FieldDef and `/meta`, never into DTOs automatically, with a GIN index for filterable ones. |
| 13 | Database layout: one schema with prefixes, or a PostgreSQL schema per module? | One schema with `<module>_` prefixes and a guard test on ownership. This keeps Alembic simple. Revisit only if DB-level grants per module become a requirement. |
| 14 | Should modules be able to replace platform services, such as a custom `ScopePolicy` or `ApproverResolver`? | Yes, through protocols listed in the manifest and passed at `install()` (EVT-07). No monkey-patching and no global overrides. The install report lists every replacement. |

**Owner decisions from the v3 review.** Decided: as recommended (v10, C26). (Original note: the design follows each recommendation by default until the owner decides otherwise.)

| # | Owner decision | Recommendation (designed by default) |
|---|---|---|
| 15 | Write failure and security audit out of band, on its own connection? | Yes, in the MVP (`AuditSink`), so a rollback never erases the evidence of a denial or failure. |
| 16 | Where does request tracing live? | In structured logs and, later, OpenTelemetry; never in `AuditLog`, which records business actions only (AUD-08 is P1). |
| 17 | How strong is tamper evidence? | A mandatory DB trigger now; signed daily digests of the evidence partitions later (AUD-13, P2). |
| 18 | Outbox delivery sequence? | Unordered by default, with a per-topic `ordered=True` flag keyed by `ordering_key`. |
| 19 | Delivery guarantee? | At least once, with consumer deduplication by message id; exactly once is not attempted. |
| 20 | Erasure of personal data (PRV-05): crypto-shredding of PERSONAL values, or an audited anonymize path? | An audited anonymize path now: a narrow `platform.erase` flag lets one job overwrite PERSONAL columns, blocked by any legal hold, one `AuditLog` row per erasure. Choose crypto-shredding only if signed digests (row 17) must keep verifying after erasure, since it needs per-subject keys and a decrypt on every PERSONAL read. |
| 21 | How do settings changes reach other processes? | A version row bumped on every set and read once per UoW; no pub/sub. |
| 22 | Job isolation? | A `queue` column with per-queue concurrency (`QueueDef`), so slow work cannot starve short jobs. |
| 23 | MVP scope of L3? | Logging with redaction, `AuditLog` + `AuditWriter` + `AuditSink`, `SecurityEvent`, the evidence trigger and partitions, `keep_forever`, app-scope settings, message keys in English. Events, outbox, jobs and retention purge follow in build steps B1–B3; inbox in build step B15 (v10, C5). |

**Owner decisions from the v4 review (L4).** Decided 2026-12-04: all rows 24–32 as recommended. The body of §4.4 still carries the "pending owner decision" labels; read them as decided as recommended. (Original note: each place labelled "pending owner decision §8 row N"; the owner decides.)

| # | Owner decision | Options | Reviewer recommendation |
|---|---|---|---|
| 24 | Combination rule for scope rules (B4) | (a) restrictions local to their role, plus global restrictions (principal `everyone`) applied to every path, assignee and record grants included **(recommended)**; (b) every restriction applies to every path of the actor (one role's restriction can lock out another role's grant); (c) restrictions applied only to role grants, never to assignee or record grants | (a) |
| 25 | Tree in scope: copied unit path on every Scoped row, or node id + tree resolved in SQL (B3) | (a) store the node id (`unit_id`, `owner_unit_id`) and resolve descendants in the compiled criteria **(recommended)**; (b) stamp the path and re-stamp every Scoped table on `NodeMoved` in the same UoW | (a) |
| 26 | Revocation latency (AUT-07) | (a) resolve permissions per request now; add an `access_version` row, as for settings, only if measured too slow; sessions deleted on status change **(recommended)**; (b) cache with a TTL; (c) per-process cache invalidated by `pg_notify` | (a) |
| 27 | Provisioning (IAM-04) | (a) invite or admin approval; JIT off by default, and when on it creates `invited` with no roles **(recommended)**; (b) JIT on, creating `active` with a default role; (c) invite only, no JIT at all | (a) |
| 28 | The system administrator role | (a) explicit grants kept by `sync`, no wildcard; cannot be deleted; edits allowed but audited, under the last-admin guard **(recommended)**; (b) a wildcard `*` grant; (c) a fully locked role that no one can edit | (a) |
| 29 | Delegation scope | (a) delegated keys ∩ the delegator's current rights, under the delegator's data scope **(recommended)**; (b) delegated keys checked only at creation, under the delegate's own data scope; (c) delegated keys under the union of both scopes | (a) |
| 30 | Readable but not writable | (a) 403 when readable but the action is out of scope; an identical 404 for missing and concealed **(recommended)**; (b) 404 for every scope failure (v3) | (a) |
| 31 | Default display of PERSONAL fields | (a) masked unless the actor holds reveal; no search, filter or sort on masked fields **(recommended)**; (b) shown by default, masking only where a field opts in; (c) masked, but search allowed for everyone | (a), refined by row 60 |
| 32 | MVP scope of L4 | (a) add `RolePermission`, `UserSession` + CSRF + logout, the single user status, last-admin + escalation guard, the bootstrap CLI, login events and the concealed-404 contract test; defer org rules, scope rules, delegation, grants, explain and service identities to B4/B5/B9/B15/B17; IAM-12 session list in B15 **(recommended)**; (b) keep the v3 MVP list and add these in B5 | (a) |

**Owner decisions from the v5 review (L5).** **Decided 2026-12-04: rows 33–36 as recommended** (the "pending" labels in §4.5 read as decided; row 36 defers the §8 row 9 settings UI past P1). The body of §4.5 is written with the option marked "(recommended)", each place labelled "pending owner decision §8 row N"; the owner decides.

| # | Owner decision | Options | Reviewer recommendation |
|---|---|---|---|
| 33 | Does `AssigneeGrant` give `approve` scope, or only `read`? | (a) read plus the action the work item exists for (`approve`), on that one record, still inside `K_glob` and still needing the function key **(recommended)**; (b) read only, so every holder also needs an `approve` scope rule covering the record (else submit refuses); (c) read plus every action of the record type | (a) |
| 34 | After a return and an edit, where does the next round start? | (a) restart at step 1 when the record version changed since the return, resume at the returning step when it did not; per-definition `resume_on_return=True` opt-in to always resume **(recommended)**; (b) always resume at the returning step (v4 text); (c) always restart at step 1 | (a) |
| 35 | Which date drives a number's period (`{yyyy}`, `{mm}`, reset)? | (a) `Clock.today()` by default, with an optional `date_field` on the series for posting-type dates **(recommended)**; (b) always the record's document date; (c) always `Clock.today()` | (a) |
| 36 | P1 approval scope | (a) sequential steps with `any`/`all`, reject/return/recall, delegation, SoD and the no-approver item in P1; defer n-of-m, parallel steps, escalations and reminders (WFL-07, P2) and the data-override UI **(recommended)**; (b) the full set in P1, including n-of-m, parallel steps, escalations, reminders and the override UI | (a) |

**Owner decisions from the v6 review (L6).** **Decided 2026-12-04: rows 37–41 as recommended** (the "pending" labels in §4.6 read as decided). The body of §4.6 is written with the option marked "(recommended)", each place labelled "pending owner decision §8 row N"; the owner decides.

| # | Owner decision | Options | Reviewer recommendation |
|---|---|---|---|
| 37 | List counts (I10) | (a) an exact count under the data filter, capped at N (10 000, shown as "10 000+"); keyset pages return `total = None` **(recommended)**; (b) always an exact count, uncapped; (c) never count, only "has next page" | (a) |
| 38 | Zone of date filters on INSTANT fields (I2) | (a) the business zone, consistent with `Clock.today()`; the UI states the zone **(recommended)**; (b) the user's zone from preferences | (a) |
| 39 | Bulk default and inline cap (I7) | (a) `per_record` by default, inline up to 500 rows, above that a job; `atomic` only when the action declares it **(recommended)**; (b) `atomic` by default; (c) every bulk or list action runs as a job, with no inline path | (a) |
| 40 | "Select all matching" (I7) | (a) the `QuerySpec` is re-evaluated as the actor at execution; the UI shows the count re-checked at run time **(recommended)**; (b) the ids are snapshotted when the user confirms | (a) |
| 41 | `IdempotencyRecord` retention and content (I5) | (a) 24 h, success responses only (a failed request leaves no row) **(recommended)**; (b) 7 days, success and 4xx responses; (c) kept until a manual purge | (a) |

**Owner decisions from the v7 review (L7).** **Decided 2026-12-04: rows 42–48 as recommended** (the "pending" labels in §4.7 read as decided). The body of §4.7 is written with the option marked "(recommended)", each place labelled "pending owner decision §8 row N"; the owner decides.

| # | Owner decision | Options | Reviewer recommendation |
|---|---|---|---|
| 42 | Template source in P1 (OD1) | (a) code-defined `TemplateDef`s only in P1; DB-editable templates with preview (LOC-07/08) in P2 **(recommended)**: removes most of the template-injection surface early; (b) DB-editable templates in P1, under the same sandbox | (a) |
| 43 | File delivery (OD2) | (a) stream through the app after authorization, with the fixed download headers **(recommended)**; (b) presigned object-store URLs, at most 5 minutes, disposition fixed in the signature, private bucket, used only for large files | (a) now; (b) only for large files |
| 44 | External recipients (OD3) | (a) explicit `external=True` notification types with a fixed, install-checked DTO, rendered as the initiator and audited **(recommended)**; (b) not supported | (a) |
| 45 | Scheduled report recipients (OD4) | (a) evaluate and render each copy as its recipient **(recommended)**; (b) send a link that re-runs the report under the reader's login; (c) recipients = the initiator only | (a) |
| 46 | Small-cell suppression (k < 5) on aggregates over PERSONAL dimensions (OD5) | (a) off by default, opt-in per `ReportDef` (`small_cell_k`) **(recommended)**; (b) on by default for every report; (c) not offered | (a) |
| 47 | Outbound webhook payload (OD6) | (a) thin events (event, type, id, version) and the consumer fetches with its own API key **(recommended)**; (b) the full payload, serialized as a `ServiceIdentity` with masking | (a) |
| 48 | INT-07 (outbound webhooks) priority (OD7) | (a) keep P2 in the design, recorded as a deliberate deviation from the PRD **(recommended)**; (b) P1, as the PRD has it | (a) |

**Owner decisions from the v8 review (L8).** **Decided 2026-12-04: rows 49–53 as recommended** (the "pending" labels in §4.8 read as decided). The body of §4.8 is written with the option marked "(recommended)", each place labelled "pending owner decision §8 row N"; the owner decides.

| # | Owner decision | Options | Reviewer recommendation |
|---|---|---|---|
| 49 | API versioning (API-13, P1) | (a) an `/api/v1` prefix from day one; deprecation later through `RouteSpec.deprecated` plus `Deprecation`/`Sunset` headers, needed once B15 API keys give the API outside callers **(recommended)**; (b) no prefix | (a) |
| 50 | Delete transport | (a) `POST /{id}/delete` with a body `{version, _reason}`, matching the approved body-version rule **(recommended)**; (b) `DELETE` with `If-Match` and a reason header; (c) `DELETE` with a body | (a) |
| 51 | Rate-limit store | (a) PostgreSQL for the security limits (login, invalid API key, reveal), counted over the evidence rows they already write, and the reverse proxy for generic per-address and per-key rates **(recommended)**; (b) in-process counters; (c) the reverse proxy only | (a) |
| 52 | Process model | (a) separate `web`, `worker` (jobs, outbox, inbox) and `scheduler` processes; embedded workers only as a dev opt-in, refused in prod **(recommended)**; (b) workers and scheduler embedded in `web` | (a) |
| 53 | API documentation in prod (API-12) | (a) admin-only `/openapi.json` (`platform.api.docs`), no Swagger UI in prod **(recommended)**; (b) off in prod; (c) public | (a) |

**Owner decisions from the v9 review (L9).** **Decided 2026-12-07: rows 54–60 as recommended** (the "pending" labels in §4.9 read as decided; row 60 refines row 31). The body of §4.9 is written with the option marked "(recommended)", each place labelled "pending owner decision §8 row N"; the owner decides.

| # | Owner decision | Options | Reviewer recommendation |
|---|---|---|---|
| 54 | Client message catalog (LOC-01/04) | (a) the server's `MessageCatalog` exported per locale (a content-hashed file written by the CLI `export-messages`; an ETag'd endpoint is the alternative form of the same option), and the client formats it with ICU from `code` + `params` **(recommended)**: one source of truth; (b) separate client catalogs maintained beside the server's | (a) |
| 55 | RTL (LOC-09, P3) | (a) logical CSS properties and `dir` from the locale now; RTL testing deferred to LOC-09 **(recommended)**: almost free now, a retrofit is expensive; (b) physical properties now, all RTL work deferred to LOC-09 | (a) |
| 56 | Zone indicator | (a) show the zone abbreviation whenever the display zone differs from the business zone **(recommended)**: reconciles §4.1 (display in the user zone) with §8 row 38 (filters in the business zone); (b) always show the zone; (c) never show it | (a) |
| 57 | Generic record client | (a) `recordClient(rt)` over the generated component types, per-type SDK functions in module code **(recommended)**; (b) generate a registry mapping each `rt` to its per-type SDK functions | (a) |
| 58 | Styles under the CSP | (a) keep strict `style-src 'self'`, check every primitive under it, fall back to style hashes for fixed text, never `'unsafe-inline'` **(recommended)**; (b) allow `'unsafe-inline'` in `style-src` | (a) |
| 59 | Visual regression (TST-13, UIX-15) | (a) keep it at P2, but put axe and keyboard checks in the P0 Playwright tests now **(recommended)**; (b) visual regression in the MVP | (a) |
| 60 | Reveal semantics (my check; refines §8 row 31) | (a) PERSONAL+ values are masked for everyone in lists, forms, exports and outputs; a holder of the reveal permission sees `revealable=true` and must press Reveal, a separate rate-limited call that writes one AuditLog row per reveal **(recommended)**: every disclosure is evidenced, and the masked-token write rule stays simple; (b) row 31 read literally: holders of the reveal permission always receive plain values, with no per-view audit, and the Reveal control never appears | (a) |

**Owner decisions from the v10 buildability review (§5–§7).** **Decided 2026-12-07: rows 61–67 as recommended** (the "pending" labels read as decided). The body follows the option marked "(recommended)", each place labelled "pending owner decision §8 row N"; the owner decides.

| # | Owner decision | Options | Reviewer recommendation |
|---|---|---|---|
| 61 | Reveal in the MVP, and the masked wire value | (a) pull `FieldPolicy.reveal`, the reveal route and the Reveal control into the MVP; the limit counts existing AuditLog rows; a masked value is `null` on the wire plus a per-record `_masked: [field, …]` list, declared in OpenAPI, so no mask token is a string a client could echo; a write body carrying `_masked` → 422 `field.mask_token` **(recommended)**; (b) keep reveal in build step B5 and accept a G1 in which nobody reads a Contact email; the masked wire value still to be defined | (a) |
| 62 | Invite binding | (a) a one-time, single-use invite link with an expiry that binds (issuer, subject) at the OIDC callback, audited **(recommended)**; (b) the admin enters issuer and subject, as `create-admin` does | (a) |
| 63 | Dev and test identity provider | (a) a containerised mock OIDC server with fixed subjects for Playwright and `create-admin`, plus a pytest fake-IdP fixture; a real IdP in UAT **(recommended)**; (b) Keycloak or Dex | (a) |
| 64 | Feature switches in the MVP | (a) a minimal `FeatureDef` + `Features` (config-driven, no admin UI) in the MVP, so the request-pipeline step 5 404 is real; the admin UI in build step B17 **(recommended)**; (b) drop the "feature off" test and make step 5 a no-op until build step B17 | (a) |
| 65 | The MVP Contact | (a) Contact without `Sourced` and `Attachable`; `Attachable` returns in build step B12 and `Sourced` is scheduled in the exchange step, build step B14 **(recommended)**; (b) add `Sourced` and `Attachable` (and their steps' pieces) to the MVP | (a) |
| 66 | Search in the MVP | (a) `q` on name only; email is not searchable (it is masked anyway), so no index on email **(recommended)**; the name field still needs the trigram GIN index that §4.6 requires for `search=True` (`pg_trgm`); (b) `q` on name and email, with trigram indexes on both; (c) no `q` in the MVP, so no extension at all | (a) |
| 67 | `UniqueEmail` CONFIRM disclosure | (a) accept that the finding tells a user without the reveal permission that the address they typed is in use; it carries the code only (no record id, title or count) and is documented as an accepted disclosure **(recommended)**; (b) a server-side unique constraint only, answering every duplicate with an identical generic 409 | (a) |
