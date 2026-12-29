# UniOps as its own OpenID provider (design note r2)

Status: **approved by the user 2026-12-17, Q1–Q11 as recommended.** Slices in §13, built in order. **Slice 1 is
built** (§15), with its conformance run (§15.4). Branch `feat/base-demo`.

Decided so far:
- **OIDC sign-in: yes.** P1.3 is approved and built: the base's server sign-in, `uniops_base.identity.sign_in` and
  `oidc.py`.
- **Dex: no** (2026-12-17). UniOps' own identity becomes the OpenID provider.
- The demo signs in through the provider since slice 1 (6f19ee907). `dev.sh up --header` keeps the dev header for
  quick checks.

This note says how the provider is built: what it reuses from today's identity-api, what it adds, and how the modules
that take identity-api's token move over.

Everything about today's system is read from `origin/main` at d27d52307 (2026-12-17) with `git show`. Nothing was run
against a live system.

## 1. What UniOps does today

| Part | Today (origin/main) | Where |
|---|---|---|
| Who signs in | The `users` table in the EPMS database (`email`, `hashed_password`, `is_active`, `role`, `must_change_password`, `password_changed_at`, `mfa_enabled`, `mfa_secret`) | `identity-api/app/models/user.py`, a copy of epms-api's |
| Password hashing | bcrypt through passlib (`passlib==1.7.4`, `bcrypt==4.0.1` pinned) | `app/core/security.py` |
| Second step | **An emailed 6-digit code**, not TOTP. It is kept in Redis for 10 minutes, and resend is allowed after 60 s. It is on for everyone unless the company config turns it off. `mfa_secret` exists but nothing uses it. | `api/v1/auth.py` `login`, `mfa_challenge`, `mfa_resend` |
| Lockout | **None.** No failure counter, no lock, and no limit on tries at the emailed code. | — |
| Password reset | **No self-service.** An administrator types a new password (EPMS Users) or imports people from the ERP; both set `must_change_password`. | `epms-api/app/api/v1/users.py` |
| Password expiry | A company policy: an expired password sets `must_change_password`, and Portal forces a change before anything else. | `auth.py` `_password_expired`, Portal `ForcePasswordChangePage` |
| Tokens | One HS256 secret (`JWT_SECRET_KEY`) shared by every API: the access token lasts 8 h (`sub` = user id, `role`); the refresh token lasts 7 days, with a Redis blacklist on use and on logout. 20 services read the secret through `api-common` in `docker-compose.prod.yml`. | `core/security.py`, `core/config.py` |
| Getting into a module | Portal keeps both tokens in `localStorage` (`portal-auth`). A module whose token ran out sends the person to `portal…?returnUrl=…`; Portal's `ReturnUrlGate` sends them back with `#__session=<both tokens>` in the address; the module keeps them in its own `localStorage`. Every module has its own origin (`epms.`, `oa.`, `vms.`, `booking.`, `finance.`, `mrp.`, `inventory.`) and its own API host. | `portal/src/App.tsx`, `portal/src/lib/api.ts`, each `AppLayout.tsx` |
| Audit | `audit_log` rows for `login`, `login_failed`, `mfa_failed`, `password_changed`, `password_expired`, and MFA on/off (FIN-AUD-001: append-only, kept for 6 years or more) | `auth.py` `_audit` |

### 1.1 What the provider reuses

- **The people and their passwords as they are.** User ids stay the same: today's `sub`, the `users.id` UUID, stays
  the subject, so nothing a module stored about a person changes.
- **The bcrypt hashes**, verified as they are. Nobody has to choose a new password because of the move.
- **The emailed code** as the second step people already know, and the company's switch for it.
- **The password-expiry policy** and **"must change password"**.
- **The audit events**, under the same names where they mean the same thing (§9).
- **Portal's `safeReturnUrl` rule** (only our own origins), which becomes the provider's exact `redirect_uri` match.

### 1.2 What it does not carry over

- **Tokens in the page.** Today they sit in `localStorage`, travel in the address (`#__session=`) and can be read by
  any script on any module. With the provider, no browser ever holds a token (P1.3 §1–§2).
- **One shared signing secret.** Today any of the 20 services that hold it can mint a token for anyone. The provider
  signs with a private key only it holds; modules verify with the public key (JWKS).
- **The emailed code written to the log when mail fails** (`logger.warning("SMTP unavailable — OTP for …")`). A code
  never goes to a log.
- **Unlimited tries** at the password and at the code (§5.3).
- **One fixed initial password for imported and new people** (`INITIAL_PASSWORD`, a literal in epms-api's config; its
  comment says the EPMS frontend has it too). Anyone who knows it can sign in as any of those people who have not
  changed it yet; only the emailed code stands in the way. The provider gives new people a one-time set-password link
  instead (§5.4). *Today's value is a production matter, outside this note: see Q6.*
- Public self-registration was already removed on main (a201502ad, SEC-001). The provider has none.

## 2. The shape

```
              browser
   ┌──────────────┼─────────────────────┐
   │ module A     │ module B            │  provider (UniOps identity)
   │ page + /api  │ page + /api         │  /authorize  /token  /userinfo  /jwks
   │ __Host-session cookie (P1.3)        │  /end_session  sign-in page
   │              │                     │  __Host-idp cookie (its own session)
   └── OIDC client (base OidcSignIn) ───┘
        code + PKCE → server-side exchange (internal network)
        back-channel logout ← provider (internal network)
```

- **The provider is a base module**, `uniops_base.identity.provider`. One application mounts it:
  - in production, the identity service, rebuilt on the base at its own host (Q2);
  - in the demo, the demo app itself (§12).
- **Every module stays an ordinary OIDC client** through the P1.3 sign-in it already has. The module that hosts the
  provider is a client of it too.
- **Single sign-on falls out of the provider's own cookie:**
  - Module B's "Sign in" goes to `/authorize`.
  - The provider sees its live session and answers at once, without a password.
  - No cookie is shared between hosts, and nothing travels in the address but a one-time code.
- **The base keeps its rule:** it stores who someone is (`identity_users`). The new credentials table (§5) belongs to
  the provider module only; a module that does not host the provider never reads it.

## 3. The protocol, and nothing more

| Endpoint | Rules |
|---|---|
| `GET /.well-known/openid-configuration` | Discovery. It lists only what is offered below. |
| `GET /jwks` | The public keys: the current one, the next, and the previous until its last ID token has expired (§8). |
| `GET /authorize` | **Code flow only** (`response_type=code`). **PKCE S256 required** (`plain` refused). `redirect_uri` must **exactly** equal one registered for the client. `state` and `nonce` are required. `prompt=none` and `prompt=login`, `max_age` honoured. An error before the redirect URI is known gives the provider's own error page and never a redirect. The response carries `iss` (RFC 9207). |
| `POST /token` | `authorization_code` only. The client authenticates with `client_secret_basic` (our client's method). The code lasts 60 s, works once (a second use revokes what the first gave), and is bound to the client, the redirect URI and the PKCE challenge. It returns an ID token (5 min, RS256, `sub`, `sid`, `auth_time`, `amr`, `nonce`) and an access token for `/userinfo` only. **No refresh tokens** (§6). |
| `GET /userinfo` | `sub`, `name`, `email`. Nothing about roles: what a person may do stays in each module (P1.1). |
| `GET /end_session` | RP-initiated logout: `id_token_hint` and a registered `post_logout_redirect_uri` (§7). |

**Not offered:**
- implicit, hybrid, password or client-credentials grants;
- dynamic client registration;
- a consent screen;
- `request` objects;
- front-channel logout.

Each of these can come later with its own note.

## 4. Clients: first-party only

- **One client per module**, declared in the hosting application's configuration (not in the database, not through a
  screen).
- **Each declaration has:**
  - `client_id`;
  - the exact `redirect_uris`;
  - the `post_logout_redirect_uris`;
  - the `backchannel_logout_uri`;
  - the secret.
- **The secret** comes from the environment (by name, as dev.sh does today) and is stored only as a hash.
- **No consent:** every client is ours, and the person is told what they sign in to (the client's display name on the
  sign-in page).
- **An unknown client, a wrong secret or an unregistered redirect URI** is refused and goes to the security log (§9).

## 5. The sign-in page: password, second step, lockout, reset

The page is the provider's own, on its host: a small server-rendered page with the base's look (Q8). It runs no
script that could read a token, because there is none to read.

### 5.1 Password

- **A new table, `identity_credentials`** (user id, password hash, `must_change`, `changed_at`, second-step settings,
  failure counter, lock columns). `identity_users` itself does not change.
- **Hashes:** bcrypt, with the `bcrypt` library directly (passlib is unmaintained). Imported hashes verify as they are
  (Q9).
- **An unknown email** still costs one bcrypt check, and every failure says the same thing: "Email or password is
  wrong". The page never tells whether an account exists.
- **"Must change"** and **expiry** work as today: after the password, the provider asks for a new one before it lets
  the person in.
- **Longer than 72 bytes:** bcrypt reads only the first 72 bytes. Verifying cuts there, as passlib and bcrypt 4 did,
  so imported hashes still verify. **Setting** a password (slice 4) refuses one over 72 bytes with a plain message,
  instead of cutting it silently (base-demo-co, 2026-12-17).

### 5.2 Second step

- **The emailed 6-digit code, as today** (Q3), with these changes:
  - kept **hashed** in the database instead of Redis (the base has no Redis);
  - **5 tries per code** (4 since 2026-12-29, one under the pair lock), used once, lasting 10 minutes;
  - resend after 60 s, at most 5 an hour.
- **The company switch** decides who gets the second step, as today.
- **TOTP** (an authenticator app) can come later as a choice per person (`amr` then says `otp`).

### 5.3 Lockout

Today there is none. P1.1b Q1 ("Unlock") was deferred to P1.3, and P1.3 §8 gave it to the provider. With UniOps as
the provider, it comes back here:

- **10 failures in 15 minutes** (wrong password or wrong code) lock the account for **15 minutes**, and it then
  unlocks by itself (Q4). *Changed 2026-12-29 (the user): 5 failures from one address lock the account from that
  address only, and 30 from any addresses lock it everywhere (§16.2), so a stranger cannot keep a person out with ten
  tries while guessing stays limited.* The screen says "Too many attempts. Try again later or ask an administrator", the same words
  for every account.
- **Per address:** a separate limit on failures, so one machine cannot lock many people in a row.
- **Unlock now**, as P1.1b drafted it:
  - key `identity.users.unlock`;
  - rule R13: not yourself, and the target's keys ⊆ yours;
  - an **Unlock** row action on Users.
  
  The lock columns go on `identity_credentials`, not on `identity_users`.
- **A deactivated person** is refused at the password step, as at every module (P1.3).

### 5.4 Reset and first password

- **A one-time link instead of a typed or shared password.** It works once, lasts 30 minutes, and is stored as a hash
  (the token pattern of `qr-one-time-tokens.md`).
  - An administrator sends a "set your password" link.
  - New and imported people get the same link instead of `INITIAL_PASSWORD`.
- **"Forgot password"** on the sign-in page sends the same link to the email on file (Q5). The page always says "If
  the address is known, a link is on its way".
- **A completed reset** ends the person's provider sessions and signs them out of the modules (§7).

## 6. Sessions: the provider's and each module's

| | Provider session | Module session (P1.3, unchanged) |
|---|---|---|
| Cookie | `__Host-idp` on the provider's host | `__Host-session` on the module's host |
| Kept | A server-side row with the cookie's hash only (P1.3's pattern) | The same |
| Idle / absolute | **2 h / 12 h** (Q7) | 30 min / 12 h |
| Ends at | Sign out, reset, lock by an administrator, deactivate, "Sign out everywhere" | Its own sign out, its timeouts, or the provider's back-channel message (§7) |

- **No refresh tokens.** A module's session is server-side. When it ends, the module's "Sign in" goes back to
  `/authorize`, which answers at once while the provider session lives.
- **The ID token's `sid`** names the provider session. Each module keeps it on its own session row, so the provider
  can name which module sessions to end.
- **`auth_time` and `max_age`** let a module ask for a fresh password before something sensitive (e.g. starting
  Login-as). This is offered, not used in the first slices.

## 7. Signing out of every module

- **Sign out in a module:**
  1. The module ends its own session.
  2. It sends the browser to `/end_session` with the ID token and its registered `post_logout_redirect_uri`.
  3. The provider ends its session.
  4. Server to server, the provider sends a **back-channel logout token** (a signed JWT with `sid` and the logout
     event) to every module that had a session under that `sid`.
  5. Each module ends those sessions.
  
  The other tabs and modules learn it at their next request (401 → "You have been signed out", P1.3 §6).
- **"Sign out everywhere"** on a person (P1.3 slice 4), a reset, a lock by an administrator, or a deactivation: the
  provider ends all their provider sessions and sends the back-channel message for each.
- **Limit:** a module that is down when the message is sent keeps that session until its own idle timeout (30 min).
  The provider tries again for a few minutes and logs each failure.
- **Client side, in the base:** `OidcSignIn` gains `end_session` (P1.3 Q9 assumed the provider would have it) and a
  `POST /auth/backchannel-logout` receiver that verifies the logout token like an ID token. Both are small and are
  tested against the provider and against the fake provider used by the tests.

## 8. Signing keys and rotation

- **RS256** (our client accepts RS256, ES256 and PS256, so any of them works; RS256 is the most widely supported).
- **Where the keys live:** the private keys are in the provider's database, encrypted with a key from the
  environment (`IDENTITY_KEY_ENCRYPTION_KEY`). Only the provider's process reads them.
- **The cycle:**
  - The **next** key is published in `/jwks` at least a day before it signs.
  - The **current** key signs.
  - The **previous** key stays published until its last ID token has expired (minutes).
- **Rotation runs by itself every 90 days**, and an administrator can rotate now (a security log event).
- **Our client already copes:** it reads `/jwks` again when it meets an unknown `kid` (`oidc.py` `_key(refresh=True)`),
  so a rotation needs no module change.

## 9. Audit and security log

**Every event goes to the base's security log** (append-only) **and** to the `uniops_base.identity.security` logger,
as P1.3's do. **None ever contains** a password, a code, a token, a cookie, a link's secret, or a client secret.

| Event | Details |
|---|---|
| `sign_in_succeeded` | client, `amr` (`pwd`, `pwd+email_code`), address |
| `sign_in_failed` | reason: `bad_password`, `unknown_account`, `locked`, `inactive`, `code_wrong`, `code_expired` |
| `code_sent` / `code_resend_refused` | — |
| `account_locked` / `account_unlocked` | by the limit, or by whom (Unlock) |
| `password_changed` / `password_expired` / `reset_link_sent` / `reset_completed` | who sent the link |
| `provider_session_ended` | cause: `signed_out`, `idle`, `absolute`, `reset`, `locked`, `deactivated`, `everywhere` |
| `backchannel_failed` | client, after the last try |
| `client_refused` | unknown client, bad secret, unregistered redirect URI, PKCE missing or wrong, code reused |
| `key_rotated` | by the schedule or by whom |

- Today's FIN-AUD-001 names (`login`, `login_failed`, `password_changed` and so on) map onto these one to one. The
  migration (§11) keeps the old rows where they are.

## 10. Build or use a library

| | A. Authlib's provider parts | B. Our own, on PyJWT + cryptography | C. idpy-oidc (the SATOSA family) | D. A product (Keycloak, Zitadel, node `oidc-provider`) |
|---|---|---|---|---|
| Maintained | Yes, active (BSD-3). One main maintainer. | By us | Yes, smaller community | Yes |
| Gives us | The code grant with PKCE, the OpenID ID token with nonce, request checks, metadata, JWK sets (joserfc) | Exactly §3, nothing extra | A full provider, including logout and sessions | Everything, including the screens |
| We still write | The sign-in page, sessions, second step, lockout, reset, key storage and rotation, back-channel logout, and **an adapter**: its provider side has Flask and Django integrations, not FastAPI. Its storage hooks are synchronous, and our database access is async. | All of §3 plus the same list | Its configuration, storage and page integration (synchronous, framework-specific) | Integration only. A new service to run and patch, with its own user store beside ours. |
| Fit | Good for the protocol core. The async adapter is the risk. | Small surface (first-party, code + PKCE only); the risk is in the details | Heavy for first-party only | **Ruled out:** the user chose UniOps' own provider (as for Dex) |

**Recommendation (Q1): A.**
- **Start with a short spike:** discovery, authorize and token against our own `OidcClient`. If the async adapter
  grows past a small, readable layer, switch to B and say so before building on.
- **Either way, before we rely on it,** run the OpenID Foundation's conformance suite (open source, runs locally in
  Docker) against the demo's provider, with the Basic OP profile limited to what §3 offers. Our own `OidcClient` is
  the first consumer in the tests.

## 11. Moving the modules that take identity-api's token

The provider and identity-api run side by side for a while. The order:

- **M0. The provider stands up beside identity-api.**
  - **Credentials** (`hashed_password`, `must_change_password`, `password_changed_at`, `mfa_enabled`) are copied into
    `identity_credentials` under the same user id.
  - **Lockout** applies only to the provider's page.
  - **No module changes.**
  - The copy runs again until M1, so a password changed the old way still works; from M1 on, passwords change only in
    the provider.
- **M1. Portal signs in through the provider.**
  - Portal's backend becomes an OIDC client.
  - For the modules that still take the old token, Portal then mints today's HS256 access and refresh tokens and hands
    them over as now (`#__session=`).
  - **No legacy module changes.**
  - From here, `/auth/login` on identity-api is closed: every sign-in passes the provider's lockout and second step.
- **M2. Modules move one at a time** to the P1.3 sign-in (a server session, page and API on one origin).
  - Modules built on the base first (Sales, HR, VMS as they move onto it); each needs only its client entry and its
    environment.
  - A legacy SPA with a separate API host needs its API served under its page's host (the edge proxy) first. That is
    one small change per module, planned with its owner.
- **M3. Retire the old path** once no module takes the HS256 token:
  - remove identity-api's token endpoints, Portal's minting and `#__session=`;
  - rotate `JWT_SECRET_KEY` one last time and remove it.

**Calls between services** that carry today's token (the authz endpoints, approval-api) are not sign-ins. They keep
working until their own note (P1.3 Q12: Bearer tokens later).

## 12. The demo

- **Same stack, no outside service:**
  - The demo app mounts the provider at `https://<host>:5198/idp` and is its only client. The demo's sign-in reaches
    it in process, through the app itself: no network and no certificate between the two.
  - The two cookies (`__Host-idp`, `__Host-session`) share the host under different names.
  - The back-channel message goes to itself.
- **https returns to dev.sh** (the throw-away CA of 2d23e86d3, without Dex).
- **The seeded people get passwords** made once into `.devstack/users.txt` (never printed), as before.
- **Mail:** the demo sends none. An emailed code or a reset link goes to a **dev-only outbox** that the page shows
  only where the server says it has one (like the network picker) (Q10).
- **Tests:** the demo's sign-in tests move from the fake provider to the real one in process, and the base keeps its
  fake provider for the client's own tests.

## 13. Slices (after the user's answers)

1. **Protocol core.**
   - The library spike (Q1) comes first.
   - Discovery, JWKS (one key), authorize (S256, exact redirect), token, userinfo.
   - Clients from configuration, the provider session, password only.
   - The demo signs in through it (dev.sh https again).
   - The conformance suite's basic run.
2. **Second step and lockout.**
   - The emailed code with the dev outbox.
   - The limits of §5.3.
   - Unlock (key, R13, row action).
   - The §9 events.
3. **Signing out everywhere.**
   - `end_session` and back-channel logout (provider and base client).
   - "Sign out everywhere", reset, lock and deactivate reaching every module.
4. **Reset and first password:** the one-time links, "Forgot password", "must change" and expiry.
5. **Key rotation:** the schedule, "rotate now", and a read-only screen of keys and clients.
6. **The bridge for today's modules** (M0–M1, §11). It touches production modules and Portal, so it gets its own
   approval and its own release plan.

## 15. Slice 1 as built (2026-12-17)

### 15.1 Commits

| Commit | What |
|---|---|
| d6484077b | The base: `uniops_base.identity.provider` (discovery, JWKS, authorize, the sign-in page, token, userinfo), four tables, the §9 events |
| 0f6b63d85 | The password check runs in a worker thread, never on the event loop (bcrypt costs 100–300 ms of CPU) |
| 6f19ee907 | The demo signs in through it; `dev.sh up` is https again; the demo's sign-in tests use the real provider |
| 88c4718c3 | "Sign in again" after signing out sends `prompt=login`, so someone else can sign in on that browser |
| c995d582f | The sign-in page works in a browser: `Referrer-Policy: same-origin`, CSP `form-action` |

Reviewed and approved by base-demo-co, commit by commit.

### 15.2 How it is built

- **Library:** Authlib 1.9.12 with joserfc 1.8.0, both pinned exactly; bcrypt 5.1.0.
- **Authlib behind FastAPI:** Authlib's hooks are synchronous, and the base's database is not.
  - The endpoint loads what the hooks need before Authlib runs and writes what they queued after.
  - `oauth.py` cannot reach the database: a test reads its imports.
  - A code is stored before its redirect leaves; if it cannot be stored, the person gets an error page.
- **PKCE:** `S256Only`. Authlib's own extension asks PKCE of public clients only, and reads a missing method as
  `plain`. A test fails if anyone registers Authlib's extension instead.
- **Tables** (on the identity metadata, only where the provider is imported): `identity_credentials`,
  `identity_provider_sessions`, `identity_provider_codes`, `identity_provider_tokens`. Codes, cookies and tokens are
  kept as their SHA-256 only.
- **The subject** (`sub`) is the person's `identity_users.user_id`.
- **The demo:** `DEMO_SIGN_IN=oidc` with `DEMO_OIDC_CLIENT_SECRET`, `DEMO_IDP_KEY_FILE` (mode 600) and
  `DEMO_PASSWORDS_FILE`. dev.sh makes them once in `.devstack`, and the seed gives each person their password once.

### 15.3 Differences from the note, accepted in review

- **`__Host-idp` has `Path=/`,** not `/idp`: the `__Host-` prefix allows no other path. The cookie is only ever
  sent to the provider's host.
- **CSP `form-action`** on the sign-in page names `'self'` and the origins of every client's redirect URI. A browser
  applies `form-action` to the redirect after the POST as well, so `'self'` alone would stop a module on another
  host from receiving its code.
- **Authlib's logger is held at INFO.** At DEBUG it writes every issued token in full.
- **A parameter given twice** is refused.
- **A code used a second time** revokes the access tokens the first use gave, and goes to the security log
  (`idp_client_refused`, reason `code_reused`).
- **`prompt=login`** is passed on by the base's sign-in. "Sign in again" after signing out uses it, so someone
  else can sign in on that browser. Any other prompt but `none` is refused at `/auth/login`.
- **`email_verified` is false:** an administrator typed the e-mail; the provider never checked it.

### 15.4 Open and limits

- **The conformance run** (§10): the Basic OP plan sends PKCE in one module only, and the provider requires it of
  every client. Decided by base-demo-co on 2026-12-17: patch the suite, never the provider.
  - The suite (release-v5.3.5) always sends S256, and the report says "suite patched to send PKCE S256; not
    certification-valid".
  - The patch stays in a scratch clone.
  - The suite's clients come from a demo-only, opt-in setting (`DEMO_IDP_EXTRA_CLIENTS`, 95c40ffbd).
- **The conformance result** (2026-12-17). The plan was `oidcc-basic-certification-test-plan`, with discovery, a
  static client and client_secret_basic. It ran in throw-away containers against a renamed dev.sh stack, which was
  removed afterwards. **Suite patched to send PKCE S256; not certification-valid.**

  | Outcome | Modules |
  |---|---|
  | Passed (20) | server, response-type-missing, userinfo-get, userinfo-post-header, scope-email, alternate-happy-flow, display-page, display-popup, prompt-none-not-logged-in, prompt-none-logged-in, max-age-10000, unknown-parameter, id-token-hint, login-hint, ui-locales, claims-locales, codereuse, codereuse-30seconds, ensure-post-request-succeeds, ensure-request-with-valid-pkce-succeeds |
  | Right, waiting for a screenshot (2) | prompt-login and max-age-1: the second password page is shown and `auth_time` is later; the suite asks a person to upload a screenshot |
  | Our error page, as §3 says (2) | ensure-registered-redirect-uri and ensure-request-object-with-redirect-uri: the provider's own 400 page and no redirect; the scripted browser has no step for an error page |
  | Skipped, nothing to test (5) | scope-address, scope-phone, scope-all (not offered); unsigned-request-object (refused as unsupported, which is allowed); refresh-token (none issued) |
  | Warnings by design (4) | userinfo-post-body (the token is read from the header only); scope-profile (`name` is the only profile claim); acr-values (no `acr`); claims-essential (no `claims` parameter) |
  | Failed by design (2) | ensure-request-without-nonce (condition 2: nonce required); server-client-secret-post (condition 3: client_secret_basic only) |

  The first runs found three real defects. Each was fixed in its own commit, with tests that fail on the code before:
  - 2df4d4a15: `/authorize` takes POST with a form (OIDC Core 3.1.2.1).
  - 7a7afa43b: a request object is refused before what may be inside it is checked.
  - 34dd91965: the ID token carries `sub` alone of the person's claims (OIDC Core 5.4).
- **Later slices:**
  - one key, with no rotation (slice 5);
  - no `end_session` and no back-channel logout (slice 3). A module's sign-out leaves the provider's session, which
    answers the next sign-in at once, unless the page asks with `prompt=login`;
  - no second step and no lockout (slice 2);
  - "must change" is not enforced yet (slice 4).
- **A lesson learned:** a form page needs a real-browser check. curl and the test client passed while every browser
  was refused (`Referrer-Policy: no-referrer` makes a browser send `Origin: null`). Every stack check of the sign-in
  now includes a Playwright Chromium run.

## 16. Slice 2 as it is built

### 16.1 Every number is a setting

The user asked (2026-12-17) for every number of the sign-in to be configuration. They are one object,
`ProviderLimits` (`uniops_base/identity/provider/limits.py`), with today's values as defaults. The hosting
application reads it from its environment with a prefix (the demo's is `DEMO_IDP_`).

A value out of its bounds, a value that is not a whole number, or two values that do not fit together refuse to
start, with a message that names the variable. The values in effect are in the start-up row of the security log.

| Variable (demo) | Default | Bounds | What |
|---|---|---|---|
| `DEMO_IDP_LOCK_FAILURES` | 30 | 3–100 | failures within the window that lock an account, from any addresses (§5.3; 10 until 2026-12-29) |
| `DEMO_IDP_LOCK_PAIR_FAILURES` | 5 | 3–100 | the same, for one account from one address: locks that pair only (#5); at or above the one above it adds nothing (10 until 2026-12-29) |
| `DEMO_IDP_LOCK_ADDRESS_FAILURES` | 300 | 3–10000, ≥ `DEMO_IDP_LOCK_FAILURES` | from one address, any accounts: a flood guard, high so one office behind one NAT is not locked out (#5) |
| `DEMO_IDP_LOCK_ADDRESS_ACCOUNTS` | 10 | 3–100 | an address whose failures in the window touch more distinct accounts than this is locked: a spray guard (#5, event `idp_address_locked_spray`) |
| `DEMO_IDP_LOCK_WINDOW_SECONDS` | 900 | 60–86400 | the window the failures are counted in |
| `DEMO_IDP_LOCK_SECONDS` | 900 | 60–86400 | how long a lock lasts; it then ends by itself |
| `DEMO_IDP_SESSION_IDLE_SECONDS` | 7200 | 300–86400 | the provider session ends after this long unused |
| `DEMO_IDP_SESSION_ABSOLUTE_SECONDS` | 43200 | 300–604800, ≥ idle | and after this long in any case |
| `DEMO_IDP_CODE_LENGTH` | 6 | 6–10 | digits of the e-mailed code (§5.2) |
| `DEMO_IDP_CODE_SECONDS` | 600 | 60–3600 | how long a code works |
| `DEMO_IDP_CODE_TRIES` | 4 | 1–10 | wrong tries one code allows (5 until 2026-12-29; one under `DEMO_IDP_LOCK_PAIR_FAILURES`, so a new code is reachable before the pair lock) |
| `DEMO_IDP_CODE_RESEND_SECONDS` | 60 | 10–600, < the code's life | the wait before another code |
| `DEMO_IDP_CODE_RESENDS_PER_HOUR` | 5 | 1–20 | codes one person can be sent in an hour |

- The provider session's two times were already settings in the code (`ProviderSessionConfig`), but not read from
  the environment. They are now part of this object.
- The module's own session (`DEMO_SESSION_IDLE_SECONDS` / `DEMO_SESSION_ABSOLUTE_SECONDS`) is unchanged.
- The protocol's times (a code 60 s, the ID and access tokens 5 min) are not sign-in numbers. They stay as
  they are in `ProviderSettings`.

### 16.2 The lockout as built (`ecbf50af0`)

- The failures and locks are kept in two tables, `identity_provider_failures` and `identity_provider_locks`, by key:
  `user:<id>`, `name:<SHA-256>`, or `ip:<address>` from the trusted-proxy resolver. They are not columns on
  `identity_credentials`, because a name nobody has and an address lock too, and neither has a credentials row.
- **Per account and address (#5):** each failure also counts against `<account>@<address>` (the
  `LOCK_PAIR_FAILURES` limit; that pair alone is locked, event `idp_account_address_locked`). The address-only key
  `ip:<address>` is a flood guard (`LOCK_ADDRESS_FAILURES`, 300) plus a spray guard: when an address's failures in
  the window touch more than `LOCK_ADDRESS_ACCOUNTS` (10) distinct accounts it is locked (`idp_address_locked_spray`).
  So failures on one account behind an office NAT lock that account there, not the others behind the same address.
  **Defaults since 2026-12-29 (the user):** `LOCK_PAIR_FAILURES` 5 (was 10) and `LOCK_FAILURES` 30 (was 10);
  `LOCK_ADDRESS_FAILURES` 300 and `LOCK_ADDRESS_ACCOUNTS` 10 unchanged. A stranger's tries from their own address lock
  only that pair, so the person still signs in from theirs; 30 failures from many addresses lock the account
  everywhere. Wrong codes count too, so `CODE_TRIES` is 4 (was 5), one under the pair lock: after the fourth wrong
  code the page asks for a new code before the fifth failure from that address locks the pair. An administrator's
  Unlock ends either lock.
  When the account key locks in the same failure, its pair is not locked as well. Unlock and a successful sign-in
  clear the person's pair keys too.
- **Open, for the admin-lock slice:** a lock set by the limit stops new sign-ins only. Provider sessions the
  person already holds keep working until they end. Ending them (cause `locked`, §9) belongs with an
  administrator's lock.
- On the dev stack (`DEMO_FAKE_CLIENT_IP=1`) the address limit counts the pretended address, so it can be dodged
  there. That is dev only.
- **Parallel requests:** each attempt is counted before its password is checked. Under a per-key
  `pg_advisory_xact_lock`, it reserves a failure row, and an attempt over the limit is refused with no check. So
  however many arrive at once, at most the limit's checks run per window. After the check, a failure keeps its
  row and sets the lock at the limit. A right password gives its row back and checks the lock again: a lock set
  meanwhile refuses it.
- **Timing:**
  - A deactivated person's right password does the same database work as a failure.
  - The dummy check for a name nobody has costs today's bcrypt cost. A stored hash below that cost is made
    again at the next sign-in that works, so the two converge.
- **Stated limits:**
  - A person's failures count under one key, whether their login or their e-mail was typed. A name that
    matches nobody counts under its own key (`name:` + its SHA-256). So guesses spread over names that do not
    exist never lock a real person: only the address limit holds them.
  - A guesser who knows only one of a person's login and e-mail gets no more tries from also guessing the other.
    They lead to the same key.
- **A code redeemed twice:** the second redemption marks the code row under its lock. The first redemption's
  tokens are stored under the same lock, after checking that mark. So whichever comes second is seen: the
  first's tokens are either revoked or never leave.

### 16.3 Unlock as built

- **Key:** `identity.users.unlock`, under `identity.users.read` in the identity group, so the identity module's
  zone floor holds it too.
- **Where it exists:** only where the provider is hosted. `with_provider(identity_module)` adds the key and the routes,
  because the lockout tables exist only there. The demo always adds it, since it always has the provider's
  tables; under the dev header nobody is ever locked. The demo's Administrator role holds the key.
- **Routes:**
  - `GET /identity/users/{id}/sign-in-lock` shows whether the person is locked now, their locks, and the unlocks.
  - `POST /identity/users/{id}/unlock {reason}` ends every live lock of the person now and forgets their counted
    failures.
- **R13:** refused on yourself (`user.lock_self`). Refused on a person who holds a key you lack
  (`user.lock_escalation`). Keys are compared across every zone, as for sign-in accounts, because an unlocked
  person signs in from anywhere. Refused without a reason (`sign_in.reason_required`), and when nothing is locked
  (`user.not_locked`, 409). During Login-as it is refused like every identity write.
- **Audit:** each Unlock is an audited `identity_provider_unlocks` row (who, when, why) and an `idp_account_unlocked`
  security event ("Ava Admin unlocked Rex Reader's sign-in (reason)").
- **Screens:**
  - Users gets an **Unlock** row action that opens the record's Sign-in tab. It is disabled on your own row.
  - The tab's **Lockout** section shows "Locked until …" or "Not locked", an Unlock button (a reason first), the
    locks, and "Unlocked by an administrator".
- An address lock belongs to no person. It ends by itself.

### 16.4 The e-mailed code as built

- **Order:** the password (with the lockout), then a code by e-mail, then the provider session. The ID token's
  `amr` is `["pwd", "mfa"]`; the events say `pwd+email_code`.
- **The company switch:** the feature `IDENTITY_EMAIL_CODE`, added by `with_provider` (the env ceiling: on only
  where the server's environment says so). On without a mailer refuses to start. dev.sh's `up` turns it on.
  - **Open:** the base has no screen or route that stores a feature value yet. So today the switch is the server's
    environment only: no administrator can turn it off at run time, and nothing needs to be audited. A stored,
    audited switch comes with a features screen.
- **The code:**
  - `CODE_LENGTH` digits (6), working `CODE_SECONDS` (600), and `CODE_TRIES` (4; 5 until 2026-12-29) wrong tries.
  - Used once. A try is taken atomically before the compare, so parallel posts cannot pass the tries.
  - Kept as SHA-256(the step cookie's secret, the code), so the table alone cannot be tried against every code.
  - Never logged; the mail error log says only the exception's type.
- **Resend:** after `CODE_RESEND_SECONDS` (60), at most `CODE_RESENDS_PER_HOUR` (5) codes an hour, the first one
  included. A new code replaces the old one, and its tries start again.
- **Wrong codes count toward the lockout**, under the same keys as wrong passwords, reserved before the compare.
- **The step cookie** `__Host-idp-step` is HttpOnly, SameSite=Strict, and lives as long as the step: what is left of
  its hour (at most an hour), set again with each new code. The server holds each code to its own 10 minutes, so an
  expired code says so, and "Send a new code" still works.
- **A person with no e-mail address** is refused with plain words ("There is no e-mail address for your sign-in
  code. Ask an administrator to add one."), reason `no_email`. **For the user:** the note had no answer here. This
  is the safe choice; the alternative would let such a person in with the password alone.
- **A mail that cannot be sent** says so (503), and no session is opened.
- **The demo:**
  - It mails nothing. `DEMO_DEV_OUTBOX=1` (dev.sh's `up`) keeps the codes in memory in `demo_app/outbox.py`, never
    in the base.
  - `/idp/dev-outbox` shows a mail only to whom it is for (#13, 2026-12-26):
    - A sign-in code, only in the browser of that sign-in: the one holding its step cookie (`__Host-idp-step`).
      That person's codes since the step began, none once it is used. The code page's popup is that browser.
    - The password links (sent or asked for) and the address-change notices, only to someone signed in to the demo
      who holds `identity.users.manage`, so an administrator can hand a link over. Never a code. A link's body shows
      only when the viewer may act on its person (R13, as the admin routes: no key the viewer lacks, from any zone);
      a stronger administrator's link, or one to an address nobody has, shows its subject only.
    - Anyone else (a stranger, an ordinary user) sees "No messages for this browser.", and not whether any exist.
  - It shows only the bodies of those kinds; any other kind of mail shows who it was for and its subject.
  - The base's banner on the code page says the codes of this sign-in show on the outbox page in this browser only
    (since #13; it used to say every code was visible to anyone who could open the page).
  - The code page links the outbox under its own banner. The start-up row records `DEMO_DEV_OUTBOX`.
- **Events:** `idp_code_sent` (INFO), `idp_code_resend_refused` (`wait`, `hourly`), and `idp_sign_in_failed`
  with `code_wrong`, `code_expired`, `code_spent` or `no_email`.

### 16.5 The §9 events in words (slice 2's)

- `uniops_base.security_log.REASONS` puts the provider's reason codes into words: "Tom Toronto could not sign in to
  the identity provider: wrong password", "Ray Reader was refused another sign-in code: asked again before the wait
  was over". A reason a person typed (Unlock's) is shown as typed; a code not in the list is shown as it is.
- A test reads the provider's source for every `reason="..."` it writes and fails on one without words.
- A failed sign-in names the person where the account is known (`user_name`); an unknown name stays "someone".
- A lock's end reads `2026-12-17 09:30 UTC` (the line is written once, on the server).
- The Security tab of the Audit log (`audit.security.read`, the Auditor's in the demo) shows them; checked in a real
  browser, with no raw code on the page.
- Slice 2's §9 events: `sign_in_succeeded`, `sign_in_failed`, `code_sent`, `code_resend_refused`, `account_locked`,
  `address_locked`, `account_unlocked`. `client_refused` came with slice 1. The rest of §9 comes with slices 3–5.

## 17. Slice 3 as it is built

### 17.1 `/end_session` (RP-Initiated Logout 1.0)

- GET or POST, under the issuer; discovery names it (`end_session_endpoint`). In `identity/provider/logout.py`.
- `id_token_hint`: checked with the provider's key and issuer. An expired one still names its session (the spec
  allows it). One the provider did not sign, or for an unknown client, is refused on our page.
- `post_logout_redirect_uri`: only one the client registered (`ProviderClient.post_logout_redirect_uris`), exactly,
  with `state` given back. Anything else is our 400 page, never a redirect.
- The browser's provider session ends at once **only when the hint's `sid` is this browser's session**. Without a
  hint, or with another session's, the provider asks first ("Sign out of UniOps?", its own form, CSRF cookie and
  Origin checked): a link on another site signs no one out.
- No session: the browser goes straight on. Event `idp_session_ended` (INFO), cause `signed_out`.

### 17.2 Back-channel logout (OpenID Connect Back-Channel Logout 1.0)

- **Who is told:** `identity_provider_session_clients` (sid, client) is written at /token: a module that redeemed a
  code from that session. A module that never did, or registered no `backchannel_logout_uri`, is not told.
- **The logout token:** RS256 with the provider's key, header `typ: logout+jwt`; `iss`, `aud` (the client), `iat`,
  `exp` (+2 min), `jti`, `sub`, `sid`, `events` with the back-channel logout event; never a nonce. POSTed as the form
  field `logout_token`; 200 or 204 counts as told.
- **The queue:** `identity_provider_logouts`, written in the transaction that ends the provider session. It is
  tried at once after that transaction, then every `LOGOUT_RETRY_SECONDS` (30) up to `LOGOUT_TRIES` (10), each try
  waiting at most `LOGOUT_TIMEOUT_SECONDS` (5). Each try is claimed by one process (`FOR UPDATE SKIP LOCKED`) and its
  next time is set before it is sent. After the last try: `idp_backchannel_failed` (the module, the tries, the
  error). Finished rows are purged after 7 days.
- **The loop** starts with the app (a start-up hook) and is drained by a new `BaseApp.shutdown` hook list before the
  engine is disposed.
- **Limits:**
  - A module that is down keeps that session until its own idle timeout (§7).
  - The first try runs inside the sign-out request: a slow module delays the browser's redirect by at most
    `LOGOUT_TIMEOUT_SECONDS`.
- **For slice 5 (key rotation):** `/end_session` checks a hint with the current key only. After a rotation, a hint
  signed by the previous key would get the 400 page: check it against every published key.
- **In the sign-out request, only its own:** `/end_session` sends only the messages of the session it just ended
  (`deliver(sids=)`); anyone else's backlog is the loop's (co, 164dc069d review).

### 17.3 The base's side (`OidcSignIn`, `OidcClient`)

- **The module session knows its provider session:** `identity_sessions.idp_sid` (the ID token's `sid`) and
  `identity_sessions.id_token_sealed`, the hint of the provider's sign-out. Since #15 (base04_sealed_hint) it is kept
  sealed, never raw: AES-GCM with a key from the session cookie (which only the browser holds; the server keeps its
  SHA-256), a random 96-bit nonce, the row's cookie digest as associated data. A copy of the table opens nothing; a blob
  moved to another row, or changed, does not open, and the sign-out goes on without the hint (the provider then asks).
  The cookie is set only when a sign-in completes (a new row, sealed then); Login-as never sets it. The token stays
  server-side: no API read, audit detail or export carries it (the sessions read has its own schema; a test pins it). The ID token carries `sub` alone
  of the person's claims (34dd91965). Old databases: the demo's UPGRADE adds both columns and the index.
- **Sign out:** `POST /auth/logout` ends the module's session as before. When the provider has an
  `end_session_endpoint`, it answers 200 `{"end_session_url"}` (`client_id`, the hint, `post_logout_redirect_uri`
  when configured in `OidcSettings`); otherwise 204 as before. base-ui's `signOut` goes there (an https URL only).
  The provider ends its session at once (the hint is this browser's), tells the other modules, and sends the browser
  back to the registered page.
- **`POST /auth/backchannel-logout`:** no cookie and no CSRF; the logout token is the proof. It is verified like an ID
  token (the issuer's keys, `iss`, `aud`, `iat`, `exp` when given, the leeway), with `typ` `logout+jwt` when given,
  the logout event, and no nonce. With `sid`: that provider session's module sessions end (`provider_signed_out`,
  their Login-as with them). With `sub` alone: every session of that person. 200; a refused token is 400 and
  `backchannel_logout_refused`, and nothing ends.
- **Replay** (co, 4d064a493 review):
  - `exp` and `jti` are required (Back-Channel Logout 1.0 lists them as REQUIRED).
  - A token whose `iat` is older than `OidcSettings.logout_max_age` (5 minutes, plus the leeway) is refused, whatever
    its `exp` says.
  - Each `jti` (hashed with the issuer) is kept in `identity_logout_tokens_seen` until the token would be refused
    anyway, so the same token twice is refused (`logout_token_replayed`).

### 17.4 "Sign out everywhere" and deactivation reach the provider

- The base's `revoke_sessions` (both paths use it) runs the hooks registered with `on_revoke_all(engine, hook)`, in
  the caller's transaction. Hooks are keyed by the database engine, so two apps in one process never share them.
- The provider's hook ends every live provider session of the person (cause `everywhere` or `deactivated`) and
  queues their modules' back-channel messages in that same transaction (`idp_session_ended` with the count). It then
  wakes the retry loop, which sends after `WAKE_DELAY` (1 s, so the transaction has committed). If that misses, the
  next round (`LOGOUT_RETRY_SECONDS`) sends.
- A back-channel message the base receives (`provider_signed_out`) ends the module's sessions only. The provider's
  own sessions are left alone, so nothing echoes back.
- **Not in this slice:**
  - "A reset" comes with slice 4.
  - "A lock by an administrator" has no screen: the base has only the automatic lock, whose limit is §16.2 (sessions
    survive it). **For the user:** should an administrator be able to lock an account by hand (ending its sessions
    everywhere)? The note names it in §6 and §7 but has no slice for it. Until then, "Sign out everywhere" or
    deactivation does the same.

### 17.5 The demo signs out everywhere (browser-checked)

- The demo's client registers `{base}/signed-out` as its post-logout page and `{base}/auth/backchannel-logout` as its
  back-channel URI. Its `OidcSettings` names the post-logout page. The back-channel reaches the demo in the same
  process (`InProcess`), not through nginx.
- base-ui `startState()` (`SIGNED_OUT_PATH`): on `/signed-out` the page starts as "You signed out" and the address
  becomes `/`, so "Sign in again" does not come back there.
- The provider's "Sign out of UniOps?" page has a way back: "Stay signed in" (the module's home, from its first
  redirect URI), or "To stay signed in, close this tab" when no module is named.
- Real browser (`pw/signout.mjs`):
  - Ray signs in, with a second tab, and a second "module": another browser holding the same provider session,
    signed in without a password.
  - Sign out → "You signed out." at `/`; the second tab and the second module get 401 (the back-channel); "Sign in
    again" asks for the password.
  - The confirm page's "Stay signed in" goes back still signed in; its Sign out ends both sessions.

## 18. Slice 4 as it is built

### 18.1 "Must change" and expiry (`password.py`)

- After the password, and after the code where the second step is on, the provider reads the person's credential
  before it opens the session:
  - **`must_change`** (an administrator or an import set it), or
  - **a password older than `PASSWORD_EXPIRY_DAYS`**: this first sets `must_change`, as today, and writes
    `idp_password_expired`.
- Either way the sign-in waits in `identity_provider_password_steps`, behind the `__Host-idp-pw` cookie (HttpOnly,
  SameSite=Strict). The table keeps only the cookie's SHA-256. The step lasts `PASSWORD_CHANGE_SECONDS` (10 min) and
  works once.
- The page "Choose a new password" asks for it twice. Refusals, in words, keep the person on the same step:
  - fewer than `PASSWORD_MIN_LENGTH` characters (8, as today);
  - more than 72 bytes (refused, never cut);
  - the two passwords are not the same;
  - the password in use ("Choose a password you have not been using"; the current one only, no history).
- Saving clears `must_change`, sets `changed_at`, writes `idp_password_changed`, and ends every other session of the
  person, as "Sign out everywhere" does (`revoke_sessions`, reason and end cause `password_changed`: the base's
  sessions, the provider's, and the modules by the back-channel). Then it opens the one new session with the same
  `amr` (`pwd`, or `pwd`+`mfa`). A person deactivated in the meantime gets "This sign-in has ended".
- **Differs from today:** the expiry is a setting (`<PREFIX>IDP_PASSWORD_EXPIRY_DAYS`, 0 = never). Today it is
  `CompanyConfig.password_expiry_days` in the EPMS database. The provider reads nothing from EPMS, and the base has no
  company settings page, so the setting goes with the other limits. For the user: say if expiry should instead be
  editable in a page.

### 18.2 "Send a password link" (an administrator's one-time link)

- **The key** `identity.users.password_link` (under `identity.users.read`), only where the provider is hosted
  (`with_provider`). In the demo, the Administrator role holds it.
- **The action:** `POST /identity/users/{id}/password-link {reason}`, or the "Send a password link" button in the
  Password section of a person's Sign-in tab. It is refused:
  - on yourself (`user.password_link_self`);
  - on a person who holds a key you lack, from any zone (`user.password_link_escalation`), because whoever opens the
    mail can sign in as them;
  - on a deactivated person, or one with no address (`user.no_email`);
  - without a reason;
  - where no mail can be sent (`mail.unavailable`, 503); a mail that fails keeps nothing (`mail.not_sent`).
- **The link:**
  - It is a row in `identity_provider_password_links`, keeping only the SHA-256 of its secret. The row records who,
    when and why (audited), and `idp_reset_link_sent` says "Ava sent Rex a link to set their password (why)".
  - The mail has its own kind, `password_link`; the demo's dev outbox shows its body.
  - It works once, for `PASSWORD_LINK_SECONDS` (30 min). A newer link replaces the older one.
- **Using it:**
  - The mail's address `<issuer>/password/set?t=…` moves the secret into the `__Host-idp-link` cookie (Lax, so the
    redirect from the mail carries it) and takes it out of the address. A GET spends nothing, so a mail scanner that
    opens the link uses nothing up.
  - The form follows the rules of §18.1: length, 72 bytes, not the password in use. A person with no password yet
    gets one.
  - Saving ends the link and every other live link of the person. It clears "must change" and ends every session
    (`revoke_sessions`, `password_changed`), and writes `idp_reset_completed`.
  - The page then says to sign in from the application: the link itself signs nobody in, so the code step still
    applies.

### 18.3 "Forgot password?" on the sign-in page

- **The way in and back:** the sign-in page links "Forgot password?" (`<prefix>/forgot`, carrying the client's
  request). That page asks for an e-mail address or user name and links "Back to sign in" (the same request).
- **The same answer for every name:** known, unknown, deactivated, without an address, or over the hourly cap, the
  answer is the same: 200, and "If the address or user name is known, a link to set a new password is on its way…".
  - The same statements run in the database every time: the lookup, one `INSERT … SELECT` that makes a row only for a
    known, active person with an address and under the cap, and one `UPDATE` that ends the older links only when a
    row was made.
  - The mail goes after the answer, in the process's background (`IdentityProvider.background`, drained at
    shutdown), so the answer's time does not depend on it.
  - The server keeps the reason: `idp_reset_link_sent` (reason `forgot`) or `idp_reset_link_refused`
    (`unknown_name`, `user_inactive`, `no_email`, `hourly`, `locked`).
- **The address's limit:** every request is reserved and counted as a failure of `ip:<address>`, the same path as a
  wrong password. Too many lock the address, and a locked address gets "Too many attempts…" (429), which says
  nothing about the name.
  - **A stated limit:** because Forgot requests count like wrong passwords, `LOCK_ADDRESS_FAILURES` (300 since #5,
    a flood guard) of them in the window also block normal sign-in from that address, for everyone behind it. The
    strict limits are per account (`LOCK_FAILURES`) and per account and address (`LOCK_PAIR_FAILURES`), so one
    person's failures behind a shared NAT do not lock the others there; an address whose failures touch more than
    `LOCK_ADDRESS_ACCOUNTS` (10) accounts is locked as a spray. Behind a very large NAT, raise those two, or make
    sure the provider sees each browser's real address (the trusted proxy's X-Forwarded-For).
- **The cap per person:** `FORGOT_LINKS_PER_HOUR` (3). A capped request ends nobody's live link.
- **The link:** kind `forgot`, mail kind `forgot_password` (the demo's dev outbox shows it). The mail says to ignore
  it if the person did not ask. It uses the same `/password/set` page and rules as §18.2.
- **Fixed after co's security review: the e-mail address is a credential now.** "Forgot password?" and the e-mailed
  code both go to it. So an administrator with `identity.users.manage` could have moved a stronger person's address
  to their own, asked for a link, set a password, received the code and signed in as them.
  - Changing someone else's e-mail address (the Users page's save) is refused with `user.email_escalation` (403, in
    words on the page) when that person holds any key the administrator lacks. Both sides count from any zone,
    **active or not**: otherwise deactivating the person first, a check that sees no keys, then reactivating them
    would open the same way. The sign-in name cannot be changed at all (`UserUpdate` has no `login`). During Login-as
    nothing in users is changed (refused before the service).
  - On any change of the address, whatever was pending under the old one ends: the live password links (ended
    `email_changed`), the waiting codes and the "choose a new password" steps (the provider's `on_recovery_changed`
    hook). The security event `user_email_changed` reads "X changed Y's e-mail address".
  - **Not built (for the user):** a mail to the old address saying it changed. Without it, the person whose address
    was changed by a stronger administrator hears of it only on the Audit log.

### 18.4 "Change password" (a person's own, by choice)

- **The way in:** the module's person menu "Change password" (the base's `changePasswordAction`; the demo shows it when
  signed in through the provider, not with the dev header and not during Login-as). It opens the base's
  `/auth/password?return_to=…`, offered only where `OidcSettings.password_change_url` is set. That route sends the
  browser to the provider's `<prefix>/password/change` with:
  - `client_id`;
  - where to come back to (`return_to`);
  - where to sign in again (`sign_in`: the module's `/auth/login`, back to `/auth/password`).
- **Back-to is checked:** both URLs must be on an origin the client registered (else 400), each as a plain path. A
  `return_to` with `//`, a backslash or a control character goes to the module's home instead; a `sign_in` like that
  is refused.
- **Without a provider session** the browser signs in first (`sign_in`), then comes back to the page.
- **The page asks for** the current password, then the new one twice.
  - The current password is checked with bcrypt in a worker thread. A wrong one counts toward the lockout as a failed
    sign-in does (the person's key and the address's), so a stolen session is not a free guessing page:
    `idp_password_change_refused` (`wrong_current_password`, `locked`).
  - The new one follows §18.1 (length, at most 72 bytes, not the one in use).
- **On save:**
  - `changed_at` is now and `must_change` is cleared;
  - `revoke_sessions(password_changed, keep_idp_sid=…)` ends every other session: the base's, the provider's, and the
    modules told by the back-channel. **The provider session that made the change stays, and so do the module
    sessions signed in from it** (this browser stays signed in everywhere it was);
  - `idp_password_changed`;
  - the page says "Your password is changed. Your other sign-ins were signed out." with "Back to <module>".
- **Browser-checked on the demo (Tom, two browsers):** a wrong current password is refused in words; saving signs out
  the other browser and keeps this one signed in, back in the module; the new password signs in.

## 19. Slice 5 as it is built

### 19.1 The key ring (`keys.py`)

- **Two ways to run:**
  - Without a key-encryption key, `ProviderSettings.key` is the one key, as before; nothing rotates.
  - With one (`key_encryption_key`; the demo reads `DEMO_IDP_KEY_ENCRYPTION_KEY_FILE`, which dev.sh makes, mode 600),
    the keys live in `identity_provider_keys`.
- **What is stored:** the private part is encrypted with AES-256-GCM, with the kid as associated data, and emptied
  when the key is dropped. The public JWK stays as the record.
- **The configured key becomes the ring's first key,** so the tokens it signed stay good across the switch. Without
  one, the ring makes its first key itself.
- **Each process:**
  - reads the ring at most every `KEY_CACHE_SECONDS` (60), and at start-up;
  - each time, under one advisory lock, keeps the ring in order: it makes the first key, makes the next key when
    due, and drops old keys.
- **The cycle (the rules of §8):**
  - The next key is made `KEY_PUBLISH_AHEAD_SECONDS` (1 day) before the current key's `KEY_ROTATE_DAYS` (90) end.
    It is published at once and signs from then on.
  - The current key is the newest one whose start has come. It signs ID tokens and logout tokens.
  - An old key stays published for `KEY_KEEP_SECONDS` (2 days) after its successor starts, then it is dropped.
    `KEY_KEEP_SECONDS` must be at least `SESSION_ABSOLUTE_SECONDS`, because a module keeps an ID token as its
    sign-out hint.
  - `KEY_CACHE_SECONDS` must be shorter than the publish-ahead time, so every process has read the next key before
    it signs.
- **Checked against every published key:** `/jwks` serves all published keys, and `/end_session` checks a hint
  against all of them (co's slice 3 note). The base client reads `/jwks` again when it meets an unknown kid, and a
  test signs in across a rotation.
- **The client fetches at most once a minute (co's slice 5 review).** The back-channel endpoint is public (the token
  is the proof), so a token with a made-up kid must not turn each request into a fetch of the provider's keys.
  `OidcSettings.jwks_refresh_min` (60 s) caps it: within that time an unknown kid is refused without asking. A real
  new key is published a day before it signs, so it is read long before it is needed. Tested: 50 made-up kids, no
  fetch; the provider's new key is taken after the wait.
- **A hint under a dropped key counts as no hint (co's review).** A module is another process with its own session
  length. One that keeps a session longer than `KEY_KEEP_SECONDS` holds a hint the provider can no longer check.
  Such a hint (well formed, this issuer, a kid no longer published) proves nothing, so `/end_session` asks the person
  ("Sign out of UniOps?") as it does without a hint, instead of a 400. A bad signature under a key still published,
  or a garbled hint, is still a 400. **A module's session absolute should stay at or below `KEY_KEEP_SECONDS`** (the
  base's default is 12 h; the keep is 2 days).
- **The client forgets a key the provider stops publishing (co's review).** The keys in hand are read again once
  `OidcSettings.jwks_max_age` (300 s) old, and the new set replaces them, so a dropped key (or one taken out after a
  theft) stops being trusted by running modules within that time. A fetch that fails leaves no old key trusted. The
  60 s minimum between fetches still holds (`jwks_refresh_min` ≤ `jwks_max_age`, checked at start).
- **Sign-ins still waiting end with the person's sessions (co's review).** Any `revoke_sessions` (Sign out
  everywhere, a reset, a password set by a link, deactivation, any cause) also ends the person's waiting codes and
  "choose a new password" steps, so a cookie taken earlier cannot finish a sign-in afterwards: "This sign-in has
  ended".
- **Events:**
  - `idp_key_created` ("a new signing key was published (on schedule); it signs from …");
  - `idp_key_dropped`;
  - `idp_key_rotated` (the administrator, with a reason).
  Never logged: a private key or the key-encryption key. A file readable by anyone but its owner is refused.

### 19.2 The screen's server side

- Two keys, only where the provider is hosted:
  - `identity.provider.read` (under users.read), for `GET /identity/provider`: the issuer, whether the keys rotate,
    the three numbers, each key (state next | current | previous | dropped; when made; signs from, until; published
    until; first | schedule | administrator), and the clients. Never a secret or a private part.
  - `identity.provider.rotate`, for `POST /identity/provider/keys/rotate {reason}` ("Rotate now"). The new key is
    published at once and still waits `KEY_PUBLISH_AHEAD_SECONDS` before it signs.
- Rotate now is refused while a next key is already waiting (`provider.key_pending`), and where nothing rotates
  (`provider.not_rotating`).
- In the demo, the Administrator holds both keys.
- **For the user (not built):** an emergency rotation for a stolen key, meaning the old key stops signing and leaves
  `/jwks` at once. That would sign everyone out of every module. Say if you want it, and who may do it.

## 20. Slice 6, the bridge (M0–M1): a plan, nothing built

§13 says this slice touches production modules and Portal, so it gets its own approval and its own release plan.
This section is that plan, for the user. Nothing below is built. It was written from origin/main (`d27d52307`,
2026-12-17), read only.

### 20.1 What is there today (origin/main)

- **identity-api** (`/identity/v1/auth/*`; the frontends reach it through epms-api's `/api/v1/auth/*` proxy):
  - `POST /login` with email and password. It checks `is_active` and a passlib bcrypt hash, and has no lockout. An
    expired password (`CompanyConfig.password_expiry_days`) sets `must_change_password`.
  - The second step is a 6-digit code emailed through Redis (10 min): `/mfa/challenge` and `/mfa/resend`. It applies
    when `user.mfa_enabled` or the company's `mfa_enabled` is on (on by default).
  - Tokens are HS256 with `JWT_SECRET_KEY` (python-jose):
    - access `{sub, role, type: access}` for 8 h;
    - refresh `{sub, type: refresh}` for 7 days, stateless; `/refresh` rotates it and blacklists the old one in Redis;
    - no `iss`, `aud`, `iat` or `jti`.
  - `/change-password`. There is no "forgot password". Administrators set passwords in epms-api's users routes
    (`must_change_password = true`).
- **`users`** (the schema belongs to epms-api's alembic; identity-api mirrors it): `hashed_password`, `is_active`,
  `mfa_enabled`, `must_change_password`, `password_changed_at`, `role`, `email` (unique). identity-api's own head is
  `0025_hr_role`.
- **Portal is a single-page app on nginx, with no backend.**
  - Its login page calls `/auth/login` and `/auth/mfa/challenge`.
  - It keeps `{token, refreshToken, user}` in localStorage and hands them to modules in the URL as `#__session=`
    (nav links, `ReturnUrlGate`).
  - It never refreshes. On a 401 it goes back to its login.
- **EPMS has a login page of its own**, and it is the only frontend that refreshes and that calls `/auth/logout`.
- **Thirteen services verify the HS256 token themselves**, each with its own copy of `jwt.decode`. There is no shared
  package.
- **Service-to-service tokens use the same secret:** `{sub: "service:<name>", type: "service"}` from epms-api,
  vms-api and booking-api.

### 20.2 What this changes in the plan of §11

1. **M1 assumed "Portal's backend". Portal has none.** The part that signs in through the provider and then mints
   today's tokens has to live where `JWT_SECRET_KEY` already is. **Recommended: identity-api.** It becomes the
   provider's client (confidential, code + PKCE) and mints today's TokenPair after the callback. Portal's login page
   becomes a redirect there, plus a small landing route that takes the pair the way modules already take
   `#__session=`. No new service, and no new holder of the secret.
2. **There are two login pages to close at M1:** Portal's and EPMS's own. EPMS's becomes a link to Portal's.
3. **Change password:**
   - Portal's ChangePasswordForm has to send people to the provider. The provider has "must change" and expiry, but
     no page for "I want to change my password" yet. Slice 6 needs one; it is small.
   - epms-api's administrator password routes have to become the provider's "Send a password link". Until then,
     M0's copy has to keep running.
4. **Sign-out everywhere cannot reach a token that is already out.** A legacy access token stays good for up to 8 h,
   because every service checks it alone. identity-api can refuse the next `/refresh` (a revoked-after time per
   person, which it receives through back-channel logout), but only EPMS refreshes. This is a stated limit until M2
   (or a shorter access token: a user decision, below).
5. **M3 cannot simply remove `JWT_SECRET_KEY`.** The service tokens use it too, so they need their own key first
   (P1.3 Q12) before the secret can go.
6. **Expiry lives in `CompanyConfig` today.** The provider reads a setting (§18.1). For the bridge, the provider has to
   read the company's value, or the two will disagree.

### 20.3 The release plan (when approved)

- **M0, no user-visible change:**
  - The provider service at its own host (Q2): an edge route, the certificate and DNS, its tables under
    identity-api's alembic (revision ids of 32 characters or fewer, checked on a seeded copy first), and the KEK file
    (mode 600).
  - The credentials copy runs from `users` on a schedule.
  - Checks: the conformance suite against the real host, and a sign-in by a test person that ends at the provider's
    "signed in" page, with no module involved.
- **M1, behind a switch:**
  - Portal's `VITE_SIGN_IN_VIA_PROVIDER`, and identity-api's `/auth/login` kept open, both until the trial ends.
  - Order: identity-api (the client and the minting), then Portal and EPMS's login pages.
  - Trial: IT people first, then everyone.
  - Rollback: turn the switch off; the old login still works.
  - When the trial ends: `/auth/login`, `/mfa/*` and `/change-password` close; the copy stops; epms-api's
    administrator password routes point to the provider.
- **Every step is its own release:** fingerprints checked, approval each time, and production data written only with
  the user's OK.

### 20.4 For the user (decisions)

1. **Where the minting client lives.** Recommended: identity-api (§20.2.1). The alternative is a new small Portal
   backend: one more service, and a second holder of the secret.
2. **Legacy access-token length after M1.** Today it is 8 h, so a sign-out everywhere takes up to 8 h to reach every
   module. A shorter token (for example 1 h) would make modules come back through Portal more often. With a provider
   session that is silent, but it is one more trip, and only EPMS refreshes today. **No recommendation in the note.**
3. **Password expiry:** the company's setting (`CompanyConfig`) or the provider's own setting (already open from
   §18.1). For the bridge, the company's.
4. **Seen while reading, outside this project (not checked further):**
   - identity-api writes the emailed code to its log when sending the mail fails (`auth.py:119`);
   - mdm-api's token check has no `type` check (`deps.py:31`). It holds today only because only access tokens carry
     a `role`.
   Both are worth a look by the module owners.

## 14. Questions (my recommendation first)

- **Q1. Library?** **Authlib's provider parts, after a short spike**, with our own on PyJWT as the fallback (said
  before building on); the conformance suite either way (§10).
- **Q2. Where does the provider run in production?** **The identity service, rebuilt on the base, at its own host**
  (the name is yours to choose). The alternative is inside Portal's application: one fewer service, but Portal's
  releases would then carry sign-in.
- **Q3. Second step?** **The emailed code as today** (hashed, 5 tries, no code in logs); TOTP later as a choice per
  person. The alternative is TOTP now for administrators only.
- **Q4. Lockout numbers?** **10 failures in 15 minutes → 15 minutes locked, then unlocked by itself; Unlock for
  administrators now.** The alternative is a lock until an administrator unlocks: safer against guessing, but anyone
  could lock out a colleague by typing wrong passwords.
- **Q5. Reset?** **Administrators send a link, and "Forgot password" sends one too**, only to the email on file. The
  alternative is administrators only, as today but with links.
- **Q6. The shared initial password?** **The provider stops using it** (set-password links). Separately, and only if
  you want it: today's value is in epms-api's config and, by its comment, in the EPMS frontend. Ask whoever owns EPMS
  whether to change it and expire the accounts still on it. I have not touched it.
- **Q7. Session lengths?** **Provider 2 h idle / 12 h absolute; modules unchanged (30 min / 12 h).** Trial values,
  set per deployment.
- **Q8. The sign-in page?** **Server-rendered on the provider's host** with the base's look. The alternative is a
  base-ui page: more consistent, but script on the page that handles passwords and codes.
- **Q9. Password hashes?** **bcrypt, through the `bcrypt` library**: today's hashes work, and there is no new
  dependency. The alternative is argon2id, rehashing each person at their next sign-in.
- **Q10. Mail in the demo?** **A dev-only outbox page**, shown only where the server has one. The alternative is
  the second step off in the demo.
- **Q11. Signing out of other modules?** **Back-channel logout** (§7). The alternative is to rely on short module
  sessions only: simpler, but a signed-out person stays in other modules for up to 30 minutes.
