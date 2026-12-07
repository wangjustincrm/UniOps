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
    kernel/ [0.1]  records/ [1.1]  data/ [2.1]  auditing/ [3.2]
  migrations/         # Alembic env + versions (one chain)
  manage.py           # M0 CLI: migrate [--check] [--partitions N]
  tests/              # kernel, records, data, spikes (1 and 2), evidence, architecture
  scripts/test.sh     # the one command: disposable network + postgres:15 + python:3.12-slim
```

Run everything (it creates and removes its own containers, and never reads a host `.env`):

```
cd platform-core/backend && scripts/test.sh            # extra args go to pytest, e.g. -k uow -x
```
