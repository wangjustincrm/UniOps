# platform-web

The frontend half of the platform library (`src/`) and its reference app (`app/`, the catalog pages). Stage 1,
DELIVERY_PLAN PR 4.

```
src/
  defs/        ResourceDef and the field metadata the generator writes (contract §12.5)
  transport/   send(): the cookieCsrf strategy, X-Actor check, X-Api-Compat skew, Problem → ApiProblem
  session/     PlatformProvider: /app-config bootstrap (only the latest bootstrap commits tag + config together), the
               actor fence (epoch noted at send, checked after the header and after the body), cache cleared and tree remounted on an actor change
  ui/          the only importer of react-aria-components (FD-7 winner) + styles.css (one static stylesheet)
  form/        defineForm + RecordForm: one form for page and dialog; only placement settings differ
  list/        defineList + ListView: sort, search, paging only where x-platform-source allows them
  i18n/        messages (the app's English catalog until export-messages exists)
app/           reference app: generated client in app/gen (do not edit), catalog definitions, pages
openapi/       platform.json: the backend's exported document, the generator's only input
scripts/       export-openapi.sh, generate-proxy.mjs, csp-hashes.mjs, e2e.sh, acceptance.sh
typetests/     compile-time tests of the generated client (a PATCH body without version must not compile)
e2e/           pr4.mjs: the browser test (Chromium, Firefox, WebKit as an iPhone)
csp.json       the deployment CSP every server of dist/ sends, with the two React Aria style hashes
spikes/d0-7/   the UI-base spike that chose React Aria (kept as evidence)
```

## Commands

```
npm install                       # standalone package (not in the root workspaces)
scripts/export-openapi.sh         # backend document → openapi/platform.json (disposable python container, no DB)
npm run generate                  # openapi/platform.json → app/gen (deterministic; commit the result)
npm run check:csp                 # the style hashes in csp.json still match the installed React Aria
npm run typecheck                 # app + library, then the type tests
npm test                          # unit tests (vitest, jsdom)
npm run build                     # dist/, served by the dev stack's API with the csp.json policy
scripts/acceptance.sh             # live export = openapi/platform.json, then all of the above, then a disposable dev stack, the PR 3 browser check and the PR 4 browser test
```

## Rules

- Apps and generated code import only `@platform/web` (`src/index.ts`); only `src/ui` imports `react-aria-components`.
- Styles: one static stylesheet; no library that injects `<style>`. React Aria's two fixed `<style>` elements are
  allowed by their SHA-256 in `csp.json` (DECISIONS row 58); `check:csp` fails when an upgrade changes them or adds one.
- Every answer of an authenticated operation carries `X-Actor`; an answer for another actor is never used.
