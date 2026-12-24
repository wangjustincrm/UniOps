# `app/services` — application layer

Use cases live here (STEP 1, 2026-10-29). Each service:

- works in the caller's unit of work (`self.uow`) and **never commits** — it flushes at most; the HTTP endpoint (once, at the end) or the job's unit (`isolated`) commits;
- **declares its permission** — `read_permission` / `write_permission` (CRUD), `permission` (command), or `@requires("sales.…")` on a method — and checks it before reading or writing anything; `system=True` / `system_allowed = True` only where the scheduler runs it;
- takes and returns DTOs from `app/schemas`; business rules come from `app/domain` or live in the service, never in a schema;
- calls outside systems only through `app/integrations` (and external writes only through the outbox).

First services (P1, 2026-10-29): `partners.py` (`PartnerService` on the platform's `CrudService`; read `sales.read`, write `sales.config`) and `audit.py` (a record's history from `sales_audit`, read with the record's own read permission).

Subpackages (2026-12-02; each `__init__.py` is empty):

- `orders/` — orders, their views, record actions, amend, holds, payment, settings, status SQL, the later part and returns
- `intake/` — reading what comes in: SFTP files, EDI 850s, Shopify, the payment gateways, the inbox, the scheduler cycle
- `outbound/` — what goes out: the 940, shipments (945s), generated and queued files, the shadow comparison
- `invoicing/` — invoices, their views and actions, the printed documents and their layout
- `inventory/` — stock, counts, lots, transfers, items and warehouses
- `payments/` — the payments list, gateway / PayPal settlements, Shopify finance
- `config/` — connections, partners, carriers, settings, notifications, features, log levels, saved views, trees, customers
- `system/` — health, operations, the op log, audit and security logs, problems (tasks), principals, files, links, reports
