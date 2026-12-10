# platform-web

The frontend half of the platform library (`src/`) and its reference app (`app/`, the catalog pages). Stage 1,
DELIVERY_PLAN PR 4.

```
src/
  defs/        ResourceDef and the field metadata the generator writes (contract §12.5)
  transport/   send(): the cookieCsrf strategy, X-Actor check, X-Api-Compat skew, Problem → ApiProblem; always fenced
  session/     PlatformProvider: bootstrap through the generated reader only (defineBootstrap; the generator picks the
               one x-platform-op app_config operation, at the backend's prefix); only the latest bootstrap commits
               tag + config together; the actor fence (epoch noted at send, checked after the header and after the
               body; not on the public entry); cache cleared and tree remounted on an actor change; a failed
               background revalidation keeps the session
  generated.ts the entry for generated code only (@platform/web/generated: defineBootstrap); apps import
               from @platform/web
  ui/          the only importer of react-aria-components (FD-7 winner) + styles.css (one static stylesheet)
  form/        defineForm + RecordForm: one form for page and dialog; only placement settings differ
  list/        defineList (one list, written once), definePlacement (a place: what a row does, fewer columns, page
               size, fixed filter), ListView (one mounted instance; sort, search, paging only where x-platform-source
               allows them), PickerDialog and RefPicker over a `row: 'select'` placement of the same list
               extension.ts: what another module adds to a placement; relation.ts: related records in one request
               ListPage.tsx: a resource's whole main page from one line
  record/      RecordActions (the steps the server allows on this record), RecordDetails, useRecord; value.ts: how a
               field reads as text, by its kind, everywhere
  i18n/        messages (the app's English catalog until export-messages exists)
app/           reference app: generated client in app/gen (do not edit), catalog definitions, pages
gallery/       every shared component, live, in its states, on sample data and without a server (imports the public
               entry only; a unit test fails when an exported component has no section)
openapi/       platform.json: the backend's exported document, the generator's only input;
               platform.prefix-custom.json: the same export with api_prefix /svc/platform/v7 (tests only)
scripts/       export-openapi.sh, generate-proxy.mjs, csp-hashes.mjs, e2e.sh, acceptance.sh
typetests/     compile-time tests (a PATCH body without version, a placement without its fixed values must not compile)
e2e/           pr4.mjs (Chromium, Firefox, WebKit as an iPhone), placements.mjs (page, panel, pickers), requests.mjs (two people, one
               request), lib.mjs
csp.json       the deployment CSP every server of dist/ sends, with the two React Aria style hashes
spikes/d0-7/   the UI-base spike that chose React Aria (kept as evidence)
```

## Commands

```
npm install                       # standalone package (not in the root workspaces)
scripts/export-openapi.sh         # backend document → openapi/platform.json (disposable python container, no DB)
API_PREFIX=/svc/platform/v7 scripts/export-openapi.sh openapi/platform.prefix-custom.json
npm run generate                  # openapi/platform.json → app/gen (deterministic; commit the result)
npm run check:csp                 # the style hashes in csp.json still match the installed React Aria
npm run typecheck                 # app + library, unit tests (node types), then the type tests
npm test                          # unit tests (vitest, jsdom)
npm run build                     # dist/, served by the dev stack's API with the csp.json policy
npm run gallery                   # dist-gallery/index.html + phone.html: self-contained pages, open them from disk
scripts/acceptance.sh             # live exports (both prefixes) = the committed documents, then all of the above, then a disposable dev stack, the PR 3 browser check and the PR 4 browser test
```

## Rules

- Apps and generated code import only `@platform/web` (`src/index.ts`); only `src/ui` imports `react-aria-components`.
- Styles: one static stylesheet; no library that injects `<style>`. React Aria's two fixed `<style>` elements are
  allowed by their SHA-256 in `csp.json` (DECISIONS row 58); `check:csp` fails when an upgrade changes them or adds one.
- Every answer of an authenticated operation carries `X-Actor`; an answer for another actor is never used.
