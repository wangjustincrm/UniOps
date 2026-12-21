# Sales: moving to production

Written for whoever runs the move. Prepared 2026-12-21 on `release/sales-production` (dev/amir 492685474 + main d27d52307).
Background: `docs/prd/ORDER-BRIDGE.md` §11.1, `DEPLOYMENT.md` "Sales Module Release Steps". Where they differ, this file is newer.

**The one rule:** dev2 is the live sender today (940, 943, 810, Shopify, invoice email). dev2 and production must never both
run: they would read the same orders, give them the same numbers and send twice. dev2 stops before production starts.

Zoho is no longer used (owner 2026-12-21): nothing to stop there.

## Checked before the move
- Merge with main: one conflict (Portal home), resolved. One migration head in every service.
- Backend 3022 passed / 8 skipped, frontend 810 passed, tsc clean (Sales, Portal), production images build and start.
- Data move rehearsed on a blank PostgreSQL 15: 46 tables, 57,238 orders, 67,887 documents, under a minute; numbering
  sequences carried over; audit log still append-only. Production itself was not touched or looked at.

## A. Before the day
1. DNS for `sales` and `sales-api.canadaroyalmilk.com`: public A record 66.102.68.69 and internal 10.10.50.65. Both, before the edge restarts.
2. Production `.env`: `SALES_URL`, `SALES_API_URL`, the Sales origin in `ALLOWED_ORIGINS`, `SALES_PUBLIC_URL`, `SALES_SFTP_ALLOWED_HOSTS`,
   `SALES_SFTP_WRITE_HOSTS`, `SALES_SMTP_*`, `SALES_INTERNAL_EMAIL_*`, and every `SALES_SECRET_*` in `docker-compose.prod.yml`
   (Radiant, TrueCommerce, Shopify, SMTP, Amazon x3, AUTHNET, PAYPAL). Copy server to server; never by chat, email or git.
   The partner secrets go in only after dev2 is stopped (C1; owner 2026-12-21): until then production cannot reach a partner.
   Keep `SALES_SCHEDULER_ENABLED`, `SALES_EXTERNAL_EMAIL_ENABLED`, `SALES_PARTNER_WRITES_ENABLED` **false**.
3. Merge to main, build all images from an LF export, push them (the normal release).
4. Back up the production database. Deploy; `./migrate-prod.sh` (identity to `0031_sales_roles_trim`, sales to `sales40_amazon_channel`);
   restart the edge (the Caddyfile changed), only once both names resolve. Sales opens, empty, and sends nothing.
5. Every user id in dev2's Sales data exists in production's `users`. Give people their Sales roles.

## B. The move (about an hour, a quiet moment)
1. dev2: Automatic runs **Off**; wait until no run is in progress and the outbox holds nothing waiting; turn Write **off** on every connection.
   Then stop dev2's sales-api, so nobody edits there.
2. Dump: `pg_dump -Fc -t 'sales_*'` of dev2's `epms` database.
3. Production, with sales-api stopped and its database freshly migrated and otherwise empty of Sales data. The migrations seed 17 rows
   that the dump also holds, so first: `BEGIN; DELETE FROM sales_places; DELETE FROM sales_customer_nodes; COMMIT;`
   Then `pg_restore --data-only --disable-triggers --single-transaction` (needs a superuser). It is all or nothing.
4. Compare with dev2: row counts, and `last_value` of `sales_order_number_seq`, `sales_x12_control_seq`, `sales_transfer_number_seq`
   (never lower than dev2's).
5. Open Sales tasks live in EPMS's `tasks` table and are not in the dump: list dev2's open ones and handle them by hand.

## C. Switching on
1. Put the partner secrets in `.env` (A2) and start sales-api. Automatic runs still Off. Connections: Test connection on all seven.
   The folders come with the data and are already the production ones (Radiant `/prod/out`, `/prod/in`; TrueCommerce Export, Import).
2. `SALES_SCHEDULER_ENABLED=true`, Write still off: Automatic runs On for one cycle. Orders come in, nothing goes out.
   Compare a few orders, one transfer and the inventory with dev2.
3. The owner says go: the two other switches true, Write on for Shopify, Radiant, TrueCommerce. Watch the first 940 until its 997,
   then the first 945 and Shopify fulfillment, then the first 810.
4. dev2 stays off for these partners for good. Before it is used again, its partner secrets are removed.

## Going back
Before C3 nothing has been sent: stop production's sales-api and start dev2 again. After C3 dev2's numbers and data are behind:
fix forward, or move the data back the same way. Never just start dev2.
