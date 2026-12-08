# platform-core

The domain-free, ABP-aligned platform library: backend `platform_core` (Python) and, from PR 4, frontend
`platform-web` (React). It is built stage by stage per the delivery plan; each stage proves one capability end to
end (data, service, API, UI).

**Status (2026-12-08): stage 1.** PR 1, PR 2, PR 3a and PR 3b are done (local commits on `feat/platform-structure`,
not pushed). PR 4 (list and form, end to end) is done: backend (client-ready OpenAPI, `X-Actor`, `X-Api-Compat`,
`/app-config`) and `platform-web` (see its README; `scripts/acceptance.sh`). FD-7: React Aria Components.

## Which document decides what

Read the source named for the question; where two documents differ, the one named here wins.

| Question | Source | Where |
|---|---|---|
| What the owner decided, and when | `DECISIONS.md` | `docs/platform/DECISIONS.md` (this repository) |
| What is built next, in which order, and how each step is accepted; the status of every review finding | `DELIVERY_PLAN_v1_20261208.md` | design folder |
| Which class does what, where it lives, who may depend on it | `CLASS_STRUCTURE_v1_20261208.md` | design folder |
| Behaviour seen from outside: routes, bodies, headers, errors, OpenAPI extensions | `API_CONTRACT_v1_20261207.md` | design folder |
| Physical data: types, names, CHECKs, keys, partitions, upgrades | `DATA_STABILITY_CONTRACT_v2_20261207.md` (with `history/…_v1`) | design folder |
| Backend and frontend design rationale | `CORE_DESIGN_v13_20261207.md`, `FRONTEND_DESIGN_v3_20261207.md` | design folder |
| Exact data-layer signatures | `M1_BUILD_SPEC_v1_20261208.md` §2 (superseded as a plan) | design folder |
| Deviations and notes of what is built | `backend/M0_NOTES.md` | this repository |

The design folder is `/srv/uniops/backups-amir/platform-design/` (not committed, by the owner's decision of
2026-12-07; its `README.md` lists the reading order). `docs/platform/CORE_DESIGN.md` in this repository is the
historical v10 and is **not** current. Earlier review reports in the design folder's `reviews/` are kept as history;
the current state of each finding is in the delivery plan.

```
backend/
  platform_core/      # the core (the design's `platform/`; renamed, see backend/M0_NOTES.md)
    _layers.py        # rank table read by the layer guard
    kernel/ [0.1]  records/ [1.1]  data/ [2.1]  auditing/ [3.2]  schema/ [3.5]  identity/ [4.1]
    access/ [4.2]  domain/ [4.3]  query/ [6.1]  services/ [6.2]  http/ [8.1]  wiring/ [8.3]
  migrations/         # Alembic env + versions (one chain)
  manage.py           # CLI: migrate, seed, create-admin, export-openapi
  tests/              # kernel, records, data, spikes (1 and 2), evidence, architecture
  devstack/           # the dev-stack API process (not part of the library)
  modules/catalog/    # the stage-1 reference business module (schema `catalog`, its own migration chain)
  apps.py             # composition root: the business modules, in migration order
  scripts/test.sh     # the one command: disposable network + postgres:15 (ICU) + python:3.12-slim
  scripts/dev.sh      # disposable dev stack: up | check | down (PostgreSQL, Dex, API)
```

Run everything (it creates and removes its own containers, and never reads a host `.env`):

```
cd platform-core/backend && scripts/test.sh            # extra args go to pytest, e.g. -k uow -x
```

Dev stack (DELIVERY_PLAN_v1 PR 1; synthetic data on tmpfs):

```
cd platform-core/backend
scripts/dev.sh up      # PostgreSQL 15 (ICU), Dex (admin@ / viewer@example.test), API; prints the URLs
scripts/dev.sh check   # /health 200; OIDC discovery from this host and from the API container names the same issuer
scripts/dev.sh down    # removes only this stack's containers and network (label pcore.devstack=<id>)
scripts/dev_acceptance.sh  # up, check, down, and proves down leaves other pcore-* containers alone
```

Test-user passwords are generated per `up` into `.devstack/users.txt` (mode 600, git-ignored). The stack is HTTPS
end to end with a throw-away CA; `scripts/dev_browser.sh` drives a real Chromium through Dex sign-in.
