# platform-core

The domain-free application platform core described in `docs/platform/CORE_DESIGN.md` (v10).

**Status: milestone M0.** M0 covers:

- **Kernel (L0):** the base types and services.
- **Minimum metadata (L1):** criteria and the protocols L2 needs.
- **Data layer (L2):** entities and mixins, the unit of work with ranked hooks, statement filters, integrity reads, the criteria compiler and the time guard.
- **Evidence tables:** `AuditLog` and `SecurityEvent`, partitioned by month and append-only.
- **Alembic:** one version chain for the migrations.

```
backend/
  platform_core/      # the core (the design's `platform/`; renamed, see backend/M0_NOTES.md)
    _layers.py        # rank table read by the layer guard
    kernel/ [0.1]  records/ [1.1]  data/ [2.1]  auditing/ [3.2]  schema/ [3.5]  http/ [8.1]
  migrations/         # Alembic env + versions (one chain)
  manage.py           # M0 CLI: migrate [--check] [--partitions N]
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

Test-user passwords are generated per `up` into `.devstack/users.txt` (mode 600, git-ignored). Sign-in itself arrives in PR 3a.
