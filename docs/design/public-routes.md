# Public (anonymous) routes and pages in the base (design note)

Status: **r1, draft for review: no code until the user answers §5.** Branch `feat/base-demo`. Checklist row: "(a)
Public (anonymous) routes and pages" in the VMS queue. Builds on the one-time tokens of `qr-one-time-tokens.md`
(§3.1) and on P1.1b's network resolver. Rule: the base is not weaker than the module it replaces, and it does not copy
a weakness.

## 1. What VMS has (feat/vms-visitor-self-registration, read from git only)

- **Routes**: `GET` and `PUT /api/v1/public/registrations/{code}`, in the same router tree as every other route. VMS
  has no global gate: each route asks for the signed-in user through a dependency, and the public ones leave it out.
- **The page**: `/register/:code`, with a bare `fetch` (no token, no redirect on 401).
- **What it returns**: the organisation, event, contact name, date and times, the host's full name, a return note,
  the privacy notice, and, while the form is open, every visitor entry: names, phones, e-mails, job titles. Anyone
  holding the link reads them.
- **Who did it**: a fixed `UUID(int=1)` as the user id, named "<contact name> (contact)"; IP and user agent logged.
- **Rate limit**: in-process, a module-level `defaultdict(deque)` keyed by (IP, method), a 600 s window, 120 GETs and
  30 PUTs. Per worker, lost on restart, and never shrinks.
- **The IP**: the first `X-Forwarded-For` value, from anyone. A client sets it to escape the limit, and the same value
  goes into the audit log.
- **No CAPTCHA or honeypot**; 50 visitors per invitation at most; lengths checked in the browser only.
- **Not to copy**: the spoofable address; the unbounded map; the code in the path (VMS's logging middleware writes
  the path, so live codes are in its logs); every entry's personal data to the link holder; a fake user id.

## 2. What the base has today

- **The gate** is one dependency, BaseApp's `actor` (P1.3: the session's person), reached through `get_uow` (every
  service route and every `Router` route that takes a unit of work). A route with no unit of work has no actor, and
  also no audit of changes, no data scope and no commit rule. So today a public route can only be written around the
  base, which is the VMS shape.
- **Every request** passes the auditing middleware (correlation id, the request log with the route template, the
  network resolver's address and zones). `X-Forwarded-For` counts only from `TRUSTED_PROXIES` (P1.1b §10).
- **The data filter** scopes every unit of work by its actor's grant; `SYSTEM_ACTOR` is unrestricted.
- **No rate limiter** and no public page shell. base-ui's clients are the session's (P1.3 slice 3).

## 3. Proposal

### 3.1 The marker and the unit of work

- **`ModuleDef.public_routers`**: routers built with `get_public_uow` instead of `get_uow`. Nothing else is public:
  a route is public only by being declared there, and a test lists every route of the app with how it is gated (a
  route with neither unit of work is refused unless it is in an allow-list: health, the sign-in's `/auth/*`).
- **Mounted under `/api/v1/public/<module>/…`**, so an edge proxy can give the public prefix its own limits and rules,
  and a reader of a log knows at once that it was anonymous.
- **`get_public_uow`** gives a unit of work whose actor is **anonymous**:
  - `user_id = None`, `name` = the token's label when one was redeemed ("Contact of visit 1042"), else "Anonymous";
    `kind = "public"`;
  - its network from the resolver (the trusted-proxy rule, never a raw header);
  - **no keys** (a key check refuses everything);
  - the audit log and `created_by` record it as such (no fake user id: `created_by` is null and the name says who).
- **Its data scope is the token's record**: the public unit of work carries the redeemed token (qr-one-time-tokens
  §3.1), and the data filter admits only that record and its parts (`record_type`, `record_id` from the token) for
  the unit of work. Without a token, every record type reads as empty. A public route therefore cannot read anything
  its token does not open, even through a careless query (the CORE_BYPASS guard covers the Core reads).
- **The token** travels in a header (`X-Public-Token`), never in the path or the query. The page's URL carries it in
  the fragment (`/r#<token>`), so neither the server nor a proxy ever logs it.

### 3.2 The rate limit

- **`RateLimiter`** in the base, a dependency of every public route:
  - keyed by (the route's template, the client address from the resolver);
  - a sliding window per key, with limits a module sets per route (VMS's: 120 reads, 30 writes per 10 minutes);
  - **bounded**: at most N keys (default 10 000), the least recently used dropped first, and each key's entries expire
    with its window (VMS's map only grows);
  - over the limit: 429 `rate_limited` with `Retry-After`, and one security-log line per key and window (not per
    request).
- **Per process** in r1, said so in the docs: with several workers the real limit is N times the one set. A shared
  store (PostgreSQL or Redis) is Q2.
- A failed token redeem counts against the same key twice (guessing is the attack the limit is for).

### 3.3 No personal data by accident

- A public route answers with a **public schema**: a class of its own (`PublicRead`), whose fields are listed
  explicitly; a test refuses a public schema that names a field a record type marks sensitive, unless the field is
  on the token's own record and the route says why (`exposes=…`).
- VMS's form shows the entries the contact typed. Under this rule it may show them back only to the same link, which
  §3.1 already ensures, and only the fields the contact entered (not, say, a host's phone). Q3 asks whether even that is
  wanted.
- Errors say nothing about the record: an unknown, expired or used token is one answer (`token.invalid`, "This link is
  not valid any more."), whatever the reason.

### 3.4 The page (base-ui)

- **`PublicShell`**: the app's brand, one centred column, no menu, no person, no tabs. It is outside AppShell, so it
  never asks `/me` and never shows a sign-in screen.
- **`createPublicClient(base)`**: `credentials: 'omit'` (no cookie, so no ambient authority and no CSRF to defend),
  the token from the fragment in `X-Public-Token`, and every error as words on the page (no redirect).
- The page removes the fragment from the address bar after reading it (`history.replaceState`), so a screenshot or a
  shared screen does not show it.

## 4. Slices

1. **The gate**: `public_routers`, `get_public_uow`, the anonymous actor, the token's data scope, the route listing
   test; tests (deny and admit: no token, a token for another record, another purpose, a key check, a sensitive field
   in a public schema).
2. **The limit**: `RateLimiter` with its bound and expiry; tests (the limit, the bound, `Retry-After`, a spoofed
   `X-Forwarded-For` from an untrusted peer counts as the peer).
3. **The page**: `PublicShell`, `createPublicClient`; the demo's "update your details" link for a contact (with the QR
   of the tokens note): the contact sees and changes their own phone and e-mail, nothing else.

## 5. Questions (my recommended answer first)

- **Q1. How a route says it is public?** **By being in `ModuleDef.public_routers`** (built with the public unit of
  work), not a flag on a route of the normal routers: a forgotten flag cannot make a route public, and a public route
  cannot reach `get_uow`.
- **Q2. The rate limit's store?** **In process for r1**, bounded, said per worker; a shared store when a module runs
  more than one worker in production, or the edge proxy's limit (both can be on).
- **Q3. May a public page show back what the link holder entered (VMS's visitor entries)?** **Yes, only to the same
  link and only the fields entered through it**, until the link is used up. The alternative is a write-only form
  (nothing shown back), which is safer but makes corrections harder.
- **Q4. A CAPTCHA?** **Not in r1.** The token is the gate (no token, no write), and the limit slows guessing. A form
  with no token (an open sign-up) would need one.
- **Q5. Anonymous `created_by`?** **Null, with the actor's name in the audit log** ("Contact of visit 1042"), not a
  fixed user id: no fake person to keep in the users table.
