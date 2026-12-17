# P1.3: OIDC sign-in with Dex (design note, no code yet)

Status: **approved by the user 2026-12-16, Q1–Q12 as recommended.** Slices in §10, built in order. Branch `feat/base-demo`, on top
of 9ecdaf56 (P1.4 complete, feature checklist). The approved order: P1.2 → P1.4 → P1.3 (this note).

Today the demo has no sign-in. The page picks a person and sends `X-Demo-User`, the backend resolves it through the
identity tables (`DevSignIn`, refused unless `DEMO_DEV_IDENTITY=1`), Login-as rides in `X-Impersonation`, and the
network picker fakes the address in `X-Demo-Client-IP`. P1.3 replaces the first two with a real sign-in. The base code
stays the same whichever OpenID provider a deployment uses: Dex in the demo, the company's provider in production.

The reference is `feat/platform-structure` (`platform-core/backend/platform_core/identity`, `http/auth.py`, its
`scripts/dev.sh` with Dex). It was built and tested there; §9 says what to port. Read with `git show`, never checked
out here.

## 1. The flow: Authorization Code + PKCE, completed by the server

The browser never holds a token. The backend is the OIDC client (a "backend for frontend"). It does the code exchange
and keeps a **server-side session**; the browser holds only an HttpOnly session cookie.

1. **`GET /auth/login?return_to=/contacts`**. The server makes `state`, `nonce` and a PKCE verifier (S256). It stores
   them in a login-state row under the SHA-256 of a random cookie value (`__Host-login`, HttpOnly, SameSite=Lax,
   10 minutes). Then 302 to the provider's authorization endpoint (`scope=openid profile email`, `code_challenge`,
   `state`, `nonce`).
2. **The provider** signs the person in (its own page, its own MFA and lockout) and redirects to `/auth/callback`.
3. **`GET /auth/callback?code&state`**. The login-state row is taken once (single use, not expired). Then `state`
   is compared in constant time and the code exchanged with the verifier and the client secret (server to server).
   The ID token is verified: signature against JWKS (refetched once for an unknown `kid`), `iss` (exactly the
   configured issuer, also in discovery), `aud` / `azp`, `nonce`, `exp` / `iat` against the platform clock with a
   small leeway.
4. The person is found by **(issuer, subject)** in a new table `identity_external_identities`, **never by e-mail**.
   They must be active. A new session row is written and the cookies set. Then 302 to the stored `return_to`, which
   is relative only (`safe_return_to`: one leading `/`, no `//`, no scheme or host, no control characters, at most
   2 000 characters).
5. Any failure: 303 to `/auth/failed?cid=<correlation id>`. The reason (state mismatch, unknown identity, bad
   signature…) goes to a `login_failed` security event, never to the browser.

The provider's tokens are not kept. The ID token is verified and dropped, and no refresh token is asked for (no
`offline_access`). The base's session is the one thing that lasts.

## 2. Session, cookies, CSRF

- **Table `identity_sessions`**:
  - `id_hash` (SHA-256 of the cookie value; the value itself is never stored) and `user_id`;
  - `csrf_hash`, `created_at`, `last_seen_at`, `idle_expires_at`, `absolute_expires_at`;
  - `ip` and `user_agent` at sign-in, `revoked_at` and `revoked_reason`;
  - `impersonation_id` (§4).
- **Cookies**:
  - `__Host-session`: HttpOnly, Secure, SameSite=Lax, Path=/.
  - `__Host-csrf`: readable by the page, SameSite=Strict.
  - Neither outlives the absolute expiry.
  - Each sign-in rotates the session id, and a session cookie the browser already held is revoked (`rotated`).
- **Expiry** (trial values, as in platform-core): idle 30 minutes, absolute 12 hours.
  - Each request moves the idle expiry, never past the absolute one.
  - A request marked `X-Request-Kind: background` (polling, the notices' refresh) does not extend it, so an idle tab
    does expire.
- **CSRF**. Every unsafe method (POST, PUT, PATCH, DELETE) on a cookie session needs two things:
  - `Origin` (or `Referer`) must be the deployment's origin;
  - `X-CSRF-Token` must equal the `__Host-csrf` cookie, and that value must hash to the session's `csrf_hash`.
  - Otherwise 403 `auth.csrf`. base-ui's `createHttpClient` sends the header from the cookie.
- **The actor**: BaseApp keeps its `actor` dependency. In OIDC mode it is the session principal: the cookie, then the
  session row joined to `identity_users`. The rest is unchanged: network zones, `actor_here`, Login-as, grants.
- **A cookie and an `Authorization` header together**: 401 `auth.ambiguous`. Bearer tokens are not accepted in P1.3
  (Q12).

## 3. Signing out, expiry, a deactivated person

- **`POST /auth/logout`** (CSRF checked when the session is live):
  - revokes the session (`logout`) and ends a live Login-as on it;
  - clears both cookies, answers 204 with `Clear-Site-Data: "cache"`;
  - `GET` answers 405.
- **Signing out of the provider too**: if its discovery names an `end_session_endpoint`, the page then goes there
  (with `id_token_hint` not kept, so `client_id` and `post_logout_redirect_uri`). Dex is not expected to advertise
  one (to be confirmed when built), so in the demo signing out is local.
- **Deactivated or deleted person**:
  - the session lookup joins `identity_users.active` on every request and answers 401 `auth.user_inactive`;
  - deactivating a user also revokes their sessions (`user_deactivated`) and ends Login-as sessions by or of them;
  - the system actor and background jobs are not checked (they have no session).
  - Sales keeps a 30 s cache of "is this person active" because its check is an extra query. Here it rides on the
    session query the request makes anyway, so it is immediate and costs nothing (Q5).
- **Expired or revoked session**: 401 `auth.unauthenticated`. What the page does is §6.

## 4. What becomes of X-Demo-User and X-Impersonation

- **`X-Demo-User`** goes from the running demo. Every person signs in through Dex as one of the seeded people (§5).
  - `DevSignIn` stays only as the tests' injectable actor: base tests already use their own `X-Login`.
  - The person picker in the demo's header is replaced by the person's menu: their name, "Sign out".
  - The OIDC mode is the default. The header mode is refused outside tests (Q3).
- **`X-Impersonation`** moves onto the session row (`identity_sessions.impersonation_id`).
  - Starting Login-as sets it; "Back to my account", expiry (30 minutes, as now), sign-out and every refusal of
    `impersonation_resolver` clear it.
  - The resolver reads the session's id instead of a header; its checks are unchanged.
  - The consequence: Login-as covers the whole browser session (every tab), not one tab as today. The banner shows on
    every tab, which is H5 of the first UX review (Q4).
- **`X-Demo-Client-IP`** stays, DEV ONLY, so one browser can still try the intranet and the outside (§7).

## 5. Dex in the demo stack

- `demo/dev.sh up` starts one more container, `dexidp/dex` (image pinned by digest), on the stack's network.
  - Storage: memory. The password connector only: `enablePasswordDB: true`, `staticPasswords`.
  - One client, `uniops-demo`; its redirect URI is `https://<host>:<web port>/auth/callback`.
  - `skipApprovalScreen: true`.
- **Static users = the seeded people**: ava, ivy, ray, tom, eve, sam, max, rita, fay, nia, with logins as usernames
  and `<login>@example.test` (a reserved test domain) as e-mails.
  - Each `userID` is stable, so Dex's `sub` is predictable. platform-core's `dex_subject()` derives it.
  - The demo seed binds each person's (issuer, subject) in `identity_external_identities`.
- **No secret in git**. At `up`, dev.sh makes the client secret and one password per person (random). It hashes them
  (bcrypt, in a throw-away container) into `.devstack/dex.yaml` and writes `.devstack/users.txt` (mode 600) for the
  person at the keyboard. `.devstack/` is already git-ignored.
- **HTTPS**, needed by `__Host-` cookies and the provider's redirect from another machine on the office network (Q2).
  - Ported from platform-core's `make_tls`: a throw-away CA and a server certificate for the host address, valid
    2 days, CA key deleted.
  - Vite serves HTTPS with it and proxies `/api` and `/auth` to the backend, so the page, the API and the cookies
    share one origin.
  - The API trusts the CA for discovery and JWKS (`OIDC_CA_FILE`). Dex serves TLS with the same certificate.
- **`dev.sh check`**: discovery reachable from the host and from inside the API container, naming exactly the issuer
  (platform-core's `check_issuer.py`).
- Configuration only from the environment dev.sh passes: `OIDC_ISSUER`, `OIDC_CLIENT_ID`, `OIDC_CLIENT_SECRET`,
  `OIDC_CA_FILE`, `BASE_URL`, `SESSION_IDLE_SECONDS`, `SESSION_ABSOLUTE_SECONDS`. The host `.env` is never read.

## 6. The page: signed out, expired, inactive, and no redirect loop

The loop we know from Sales (the Portal's ReturnUrlGate handed an expired token back, about once a second) came from
two things:
- a page that redirects automatically on "no token";
- a sign-in step that returns a stored credential without checking it.

Both are designed out:

1. **No credential to hand back.** The browser has no token, and `/auth/login` always goes to the provider. The only
   way to a session is `/auth/callback` with a fresh code, which always opens a new session the server has just
   checked.
2. **No automatic redirect on 401.** A 401 `auth.unauthenticated` puts the app in a "signed out" state. The page
   shows "Your session ended. Sign in again", with one button to `/auth/login?return_to=<this page>`. Requests stop
   (TanStack Query paused) until then.
3. **The first visit** (no session yet) is the same page, with "Sign in", so arriving is one click. Q10 offers an
   automatic first redirect instead, with a guard.
4. **401 `auth.user_inactive`**: an "account deactivated" page, no button, no redirect (as Sales since 1f3a2df8).
5. **`/auth/failed?cid=`**: a page saying sign-in failed, with the correlation id to quote and a "Try again" button.
   It never redirects by itself.
6. A test drives the loop's shape: an expired session plus every API answering 401. It checks that the page settles
   on "signed out" with no navigation after the first.

## 7. Network zones with sessions

- Zones stay a property of **each request**: the socket's address, or X-Forwarded-For from `TRUSTED_PROXIES` only.
  They are never taken from the session or the provider. A session opened on the intranet and used from outside gets
  the outside's zones on that request, so a zoned role does not count there.
- The sign-in IP and user agent are stored on the session for the audit trail. They are not compared on later
  requests: addresses change on the move, and that check would lock people out without stopping a stolen cookie.
- Sign-in itself is open from any zone (Q11). What a person may do from outside is already the zones' job.
- `X-Demo-Client-IP` stays DEV ONLY, as the ZoneResolver's `peer_override`, so the demo can still show zones.

## 8. Unlock (P1.1b Q1, deferred to here)

Passwords, failed attempts and lockout belong to the provider (Dex in the demo, the company's provider in
production). The base still stores no password and no `locked_*` column, and has no `identity.users.unlock` key.

The base offers instead:
- **deactivate** (already there; it now also revokes sessions);
- **"Sign out everywhere"** on a person: revoke every live session, needing `identity.users.manage`. It is the base's
  answer to a lost laptop or a suspected stolen cookie.

An administrator who needs an account unlocked does it in the provider (Q8).

## 9. What to port from `feat/platform-structure` (by `git show`, adapted)

| From (platform-core/backend/…) | To (base/backend/uniops_base/…) | Changes |
|---|---|---|
| `platform_core/identity/oidc.py` (OidcClient, OidcSettings, Pkce, Claims, OidcError) | `identity/oidc.py` | `PlatformError` → `BusinessError`; the base's clock |
| `platform_core/identity/sessions.py` (Sessions, SessionConfig, LiveSession, digest, new_token, client_ip) | `identity/sessions.py` | tables `identity_*`, create_all; the base's audit / security log; the session joins `identity_users.active` |
| `platform_core/identity/csrf.py` | `identity/csrf.py` | as is (errors as `BusinessError` 403 `auth.csrf`) |
| `platform_core/http/auth.py` (auth_router, Principal, safe_return_to, cookies) | `identity/sign_in.py` | the base's actor and correlation; `ActorTags` / `X-Actor` left out (no consumer yet) |
| `platform_core/identity/models.py` (ExternalIdentity, LoginState, UserSession) | `identity/models.py` | `ExternalIdentity` points at `identity_users`; `UserSession` gains `impersonation_id` |
| `tests/identity/fake_idp.py` (in-process provider: discovery, JWKS, token endpoint, PKCE, single-use code) | `base/backend/tests/fake_idp.py` | as is |
| `devstack/check_issuer.py`, `scripts/dev.sh` (`make_tls`, `dex_subject`, the Dex config and hashing) | `demo/dev.sh`, `demo/backend/scripts/` | the demo's names and ports; the seeded people |
| `devstack/browser/sign_in.mjs` (a real Chromium signs in through Dex) | demo browser check | through the playwright container (`--network host`) |

Not ported: platform-core's `platform.user` and its anonymisation (the base keeps `identity_users`), its kernel types,
and its API keys and Bearer (not in P1.3).

## 10. Slices

1. **Server sign-in** (base):
   - the tables;
   - OidcClient, Sessions, CSRF, `/auth/login`, `/auth/callback`, `/auth/logout`, `/auth/failed` (a plain page for
     an API without a web app);
   - the session principal as BaseApp's actor, deactivation revoking sessions, Login-as on the session;
   - tests against the fake provider, a deny and an admit for each rule: state, nonce, PKCE, single use, issuer,
     audience, expiry, unknown identity, inactive person, CSRF, rotation, idle and absolute expiry, background
     requests, sign-out, Login-as across sign-out.
2. **Dex in the demo**:
   - dev.sh: TLS, Dex, users.txt, the check;
   - the seed binds the people's subjects; the demo backend in OIDC mode;
   - the demo backend tests through the fake provider (the probes below).
3. **The page** (base-ui and demo web):
   - `createHttpClient` with the CSRF header and `X-Request-Kind`;
   - the signed-out, inactive and failed pages; the person's menu with "Sign out"; the picker removed;
   - the Login-as banner from `/me`;
   - the loop test (§6 item 6); a browser check that a person signs in through Dex and back.
4. **Admin**:
   - on a person: their external identities (link by issuer and subject, unlink, with history) and their sessions
     (live ones, "Sign out everywhere");
   - the feature checklist and §8's answer recorded in P1.1b.

**Probes** (each with its admit):
1. Sign in as ray through Dex: Ray's contacts. A tampered `state` goes to `/auth/failed`.
2. A reused callback: refused (single use).
3. A person deactivated by ava: their next request is 401 `auth.user_inactive`, and the page shows the inactive page.
4. A POST without `X-CSRF-Token`: 403 `auth.csrf`; the same with it: 200.
5. Idle past 30 minutes (the test clock): 401, the signed-out page, no redirect loop.
6. Ivy's Login-as as Ray: every tab shows the banner; signing out ends it.
7. Sign in from outside (the network picker): zoned roles do not count, the same as today.

## 11. Questions (my recommendation first)

- **Q1. Tokens in the browser, or a server session?** **The server session** (§1–§2): no token in the page, so no
  token to steal through script, to refresh, or to hand back in a loop. The cost: CSRF (handled) and one origin for
  page and API (the demo has it through Vite, production through the edge proxy).
- **Q2. HTTPS in the demo stack?** **Yes, with a throw-away CA** (platform-core's `make_tls`). `__Host-` cookies need
  `Secure`, and the demo is opened from other machines by address, not only `localhost`. The person at the keyboard
  trusts the CA once per stack, or accepts the warning.
- **Q3. Keep the X-Demo-User picker in the running demo?** **No.** Sign in through Dex. The header stays only in
  tests, and a running app refuses it. Switching people means signing out and in, with the passwords in
  `.devstack/users.txt`.
- **Q4. Login-as per browser session or per tab?** **Per session** (every tab): it follows from the cookie and gives
  H5's banner on every tab.
- **Q5. The deactivated-person check: on every request or with Sales' 30 s cache?** **Every request**, on the session
  query already made. Deactivation also revokes the sessions.
- **Q6. Session lifetimes?** **Idle 30 minutes, absolute 12 hours**, set per deployment, trial values as in
  platform-core.
- **Q7. A first sign-in by someone with no linked identity?** **Refused** (`identity_unknown`, the failed page). An
  administrator links (issuer, subject) to a user. Never matched by e-mail, and no automatic user creation. The demo
  seed links the seeded people.
- **Q8. Unlock?** **In the provider.** The base offers deactivate and "Sign out everywhere" (§8). P1.1b's Q1 closes
  with this answer.
- **Q9. Sign out of the provider too?** **When the provider offers it** (`end_session_endpoint`); local only with
  Dex.
- **Q10. The first visit without a session: a "Sign in" page, or straight to the provider?** **The page, one click.**
  The alternative is one automatic redirect, then the page if a 401 follows within 30 s of a callback.
- **Q11. Sign-in from any zone?** **Yes.** Zones decide what counts on each request, not who may sign in. A key
  "may sign in from outside" could come later if wanted.
- **Q12. Bearer tokens (another service, a script)?** **Later**, with its own note: the provider's access tokens or
  the base's API keys. P1.3 answers 401 `auth.ambiguous` to a cookie with an `Authorization` header, and 401 to a
  Bearer alone.

## 12. Slice 1 as built

- **Code** (base only; the demo still runs `DevSignIn` until slice 2):
  - `identity/oidc.py`: platform-core's client, on `BusinessError`.
  - `identity/sign_in.py`: sessions, CSRF, `safe_return_to`, the `/auth/*` routes, and `OidcSignIn.current_actor`
    as BaseApp's `actor`.
  - Three tables in `identity/models.py`: `identity_external_identities`, `identity_login_states`,
    `identity_sessions` (with `impersonation_id`).
  - The routes are mounted at the root (`sign_in.mount(api)`), not under `/api/v1`, so `/auth/callback` is the
    provider's redirect URI as §1 says. BaseApp itself is unchanged.
- **Login-as**:
  - With a sign-in session, the resolver reads `identity_sessions.impersonation_id` and ignores `X-Impersonation`.
  - Start attaches the Login-as to the session.
  - End, expiry, a refusal, sign-out (`signed_out`) and deactivation (`user_deactivated`) detach it.
  - An ended one is said once (409 `impersonation.ended`); the next request is the person again.
  - R12 is unchanged.
- **Deactivation**: `UserService` revokes the person's sessions (`user_deactivated`) and ends every Login-as by or
  of them, in the same transaction.
  - A person deactivated outside the service (a script) gets 401 `auth.user_inactive` on the next request, and
    their sessions are revoked then.
- **Dependencies**: PyJWT 2.15.1 and cryptography 51.0.1 (platform-core's pins).
- **Tests**: `tests/test_sign_in.py`, 21, each refusal beside its admission. They cover:
  - state, single-use callback, a reused code, PKCE, nonce, issuer (token and discovery), audience, expiry;
  - an unknown identity, an inactive person, `return_to`;
  - CSRF (missing token, missing or wrong origin, forged token);
  - `auth.ambiguous`;
  - idle expiry with background requests, absolute expiry, rotation;
  - sign-out (405 on GET, CSRF, cookies cleared, `Clear-Site-Data`);
  - deactivation through the service and behind its back;
  - Login-as on the session (every tab, R12, the header ignored, ended once, ended by sign-out, ended by the
    target's deactivation);
  - no token, code, state, cookie value or client secret in the server's log lines.
  - The provider is `tests/fake_idp.py` (platform-core's), with the base clock.
- **Limits**:
  1. The redirect-loop test (§6 item 6) belongs to the page, slice 3.
  2. A web server's own access log (uvicorn) would record `/auth/callback?code=&state=`. The code is single use and
     needs the verifier and the client secret, but slice 2 should turn uvicorn's access log off in the demo; the
     base's request log records only the route.
  3. No end-session redirect yet (§3, Q9): slice 3, with the page.

## 13. Slice 2 as built

- **Base**:
  - The sign-in's client address (the session row, the security events) comes through the network resolver (P1.1b
    §10): `X-Forwarded-For` only from a trusted proxy, else the peer. Before, it was the socket's address: behind the
    edge proxy every sign-in came from the proxy.
  - A session revoked by its person's deactivation answers 401 `auth.user_inactive` while the person stays inactive
    (probe 3: the page shows the inactive page). Slice 1 answered `auth.unauthenticated` after a deactivation through
    the service. Once the person is active again, the old cookie is only signed out.
- **Demo**:
  - `DEMO_SIGN_IN=oidc`: `OidcSignIn` from `DEMO_OIDC_*`, `DEMO_BASE_URL` and `DEMO_SESSION_*_SECONDS`. `DemoApp.create`
    mounts `/auth/*` at the root. `DEMO_DEV_IDENTITY=1` (the header) stays for the tests and until slice 3. Neither
    set: the app refuses to start.
  - `demo_app/dex.py` (standard library only): a stable Dex `userID` per login and the subject Dex derives from it.
    dev.sh writes Dex's users from it; the seed binds each person to `(issuer, subject)` once.
  - dev.sh: `DEMO_SIGN_IN=oidc ./dev.sh up`, **opt-in until slice 3** (the page still sends `X-Demo-User`). It adds a
    throw-away CA and server certificate (90 days; made again near the end or for a new address), Dex on
    `:${DEMO_DEX_PORT:-5197}`, nginx on https with `/auth/` proxied to the api, the passwords in `.devstack/users.txt`
    and the client secret in `.devstack/oidc.secret` (600, in a 700 folder, never printed). The api joins Docker's
    default bridge to reach the issuer at the host's address. The check: Dex's discovery names the issuer, and
    `/auth/login` through nginx redirects to it.
  - No access log of the callback's query: uvicorn runs with `--no-access-log` (a structure test keeps it), and nginx
    has `access_log off` on `/auth/`.
- **Tests**: demo `tests/test_sign_in.py`, 8, against the base's fake provider. They cover:
  - the seed's bindings (once) and the dev header refused in this mode;
  - probes 1–7 of §10, each refusal beside its admission.
  - Base `test_sign_in.py` adds the proxied address (trusted proxy and untrusted peer) and the inactive answer after
    a service deactivation.
- **Limits**:
  1. `DEMO_SIGN_IN=oidc ./dev.sh up` was not run whole from the build tree: its fixed container names are the live
     demo's. `make_tls` and the Dex start ran in an isolated network. The full stack (nginx TLS, the api reaching the
     issuer through the bridge, a real browser sign-in) is checked where the demo runs, and in slice 3 with the page.
  2. The page (slice 3) still shows the person picker. In OIDC mode the api refuses its header, so the default stays
     the dev mode until the page signs in.
- **After the review (7fa653233)**: `X-Demo-Client-IP` counts with the dev header, and with the sign-in only when
  `DEMO_FAKE_CLIENT_IP=1`. The base default is off: with the sign-in, the header would otherwise name the zone and the
  address a session keeps (a test shows it ignored, and counted when said). The demo's own dev.sh sets it to 1 (the
  user tries the intranet and the outside from one browser; the reviewer's call, which the user may reverse), and
  `/me`'s `network.override` says whether the server takes it: the page shows the "Network (demo)" picker, with a
  note that it is a demo-only setting that pretends your network, only then.

## 14. Slice 3 as built

- **Base UI** (`platform-ui/session/session.ts`, domain-free):
  - `createSessionClients(base, store)`: the API client echoes the `__Host-csrf` cookie in `X-CSRF-Token` with
    `credentials: 'same-origin'`; its `background` twin adds `X-Request-Kind: background` (a poll never keeps an idle
    session alive).
  - The session's state comes from the server's answers: `/me` → signed in; a 401 `auth.user_inactive` → inactive;
    any other 401 → expired (after a sign-in) or signed out (the first visit). `retryUnlessSignedOut`: a 401 is never
    retried.
  - `sessionAccess(state)`: AppShell's blocked screens: "Sign in to use …", "Your session ended. Sign in again.",
    "You signed out." (each one link to `/auth/login?return_to=<this page>`), "This account is deactivated." (no
    link). `signInFailedAccess()`: "Sign-in failed." with the reference to quote and "Try again". Nothing redirects by
    itself (§6).
  - `signOut(store)`: `POST /auth/logout` with the token, then "You signed out", also when the request fails.
  - `/me`'s `network.override` (base `RequestNetwork.override`): the server takes a peer override (dev only).
- **Demo page**:
  - The person picker and `devIdentity.ts` are gone (Q3); the person's menu has "Sign out". The app reads only while
    signed in: the queries are disabled and cancelled on any other state (§6 item 2).
  - Login-as rides on the session: nothing is kept in the page. Starting lands on the person's Home, ending returns
    to their record in Users (ux §7 M3); a Login-as started or ended in another tab shows once the 30 s poll (or a
    return to the tab) says so, through one `/me` re-read (never a loop).
  - The "Network (demo)" picker: only where `network.override` (§13).
- **dev.sh**: Dex and https always (`DEMO_SIGN_IN` is gone from it); `DEMO_FAKE_CLIENT_IP=1` by default. nginx and
  Vite (`--dev`, now https too) proxy `/auth/` to the api but serve `/auth/failed` from the page. Dex accepts both
  ports' callbacks; the api's base URL is the port in use. The check: `/auth/login` through the web redirects to the
  issuer.
- **Tests**:
  - base-ui `session.test.tsx`, 8: the headers, the 401 states, no retry, signing out, the screens.
  - The demo's `loginAs.test.tsx`, 9:
    - the first visit (one request, then the screen);
    - the loop's shape (§6 item 6): a session that ends while every API answers 401 settles on "Your session ended",
      with no request after and no navigation;
    - inactive, the failed page, signing out;
    - the picker only with `override`;
    - polls as background requests;
    - Login-as on the session (M3, and started in another tab).
  - Base `test_network.py`: `override` both ways; the demo `test_sign_in.py`: `override` false in oidc mode, true
    when said.
- **Limits**:
  1. No end-session redirect (Q9): Dex v2.41.1's discovery has no `end_session_endpoint` (checked), so signing
     out is local, as the note expected. A provider that has one needs the page to go there after `/auth/logout`: not built.
  2. The browser check through Dex (§10 item 3) needs the running stack: dev.sh's names are the live demo's, so it
     is run where the demo runs.

## 15. Slice 4 as built (admin: a person's sign-in accounts and sessions)

- **Keys**: one per area (the controller's rule "each action its own key"; this replaces §8's
  `identity.users.manage` for "Sign out everywhere"). Both are children of `identity.users.read`:
  - `identity.users.sign_in`: view, link and unlink a person's accounts;
  - `identity.users.sessions`: view a person's live sessions and "Sign out everywhere".
  The demo's administrator holds both.
- **Accounts** (`identity_external_identities`):
  - now Revocable and Audited, with `reason` / `revoke_reason`;
  - unique among live rows only (`uq_identity_external_identities_live`); only a live row signs anyone in
    (`FIND_USER`);
  - unlinking revokes the row; linking again makes a new one, so the rows are the history.
- **Sign out everywhere**:
  - revokes the person's live sessions (`signed_out_everywhere`) and ends every Login-as by or of them (`signed_out`);
  - writes an audited `identity_session_revocations` row: who, whom, why, how many live sessions it ended.
  - The sessions list never includes the cookie or its hash.
- **Every action**:
  - needs a reason (`sign_in.reason_required`), kept on the row and as the audit rows' reason;
  - is refused on your own account (`sign_in.self`);
  - is refused on a person holding a key you lack (`sign_in.escalation`). Unlike Login-as, a linked account signs
    in from ANY network, so both sides are taken in every configured zone at once (security read 2026-12-16,
    c98d9c86b).
  Reading a person's accounts or sessions is refused the same way for a stronger person; your own you may read.
  Linking also signs in as the person from then on, so it is also refused:
  - for a person who sees rows or fields you do not, from any zone (the Login-as checks, on that person);
  - for a deactivated person (a later reactivation would hand the account over).
  An account already live anywhere: `sign_in.account_taken`.
- **Routes**, under `/identity/users/{id}`:
  - `GET|POST sign-in-accounts`, `POST sign-in-accounts/{aid}/unlink`;
  - `GET sessions`, `POST sessions/sign-out-everywhere`.
- **base-ui**:
  - a person's **Sign-in** tab (`UserSignInTab`), shown with either key, each part only with its own key;
  - accounts (link inline with a reason, unlink through a reason dialog, the history with both reasons);
  - live sessions, "Sign out everywhere" through a reason dialog, and who signed the person out and why;
  - on your own record everything is disabled, with why.
- **Demo database**: the seed's `UPGRADE` brings an existing accounts table up to date (columns, the default, the
  partial index instead of the old constraint; old rows read "SYSTEM"). Production adopts it through Alembic (phase 2
  gap 1).
- **Tests**:
  - base `test_sign_in_admin.py`, each refusal with its admission (13 since c98d9c86b: a key from another zone,
    reading a stronger person's), and `test_sign_in_admin_zones.py` (rows from another zone);
  - demo `test_sign_in.py` probe 8 through the real sign-in (signed out everywhere → 401; unlinked → the callback
    fails; linked again → signs in);
  - base-ui `identitySignIn.test.tsx`, 5.
- **Limits**:
  1. A session does not record which account started it, so unlinking takes `sign_out` (the controller's follow-up):
     the Unlink dialog's "Also sign out everywhere", ticked by default, ends every live session through the same path
     and audit row as "Sign out everywhere" (and needs `identity.users.sessions` too; without it the choice is not
     offered and the dialog says the sessions stay). "Sign out everywhere" is disabled, with why, while the person is
     not signed in anywhere.
  2. A link refused for rows or fields says so in Login-as's words (`impersonation.data_escalation`, the shared
     check).
  3. The issuer is free text (several providers are allowed); the field is filled with the one already used.
