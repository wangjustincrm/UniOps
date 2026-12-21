# Amazon channel — plan (Phase 1, 2026-12-17)

Branch `feat/sales-amazon` (from dev/amir `ddb79f42a`). Goal, user-approved 2026-12-17: Amazon.ca orders in **Orders**
like Shopify's, Amazon settlements in **Settlements** like Authorize.Net / PayPal, Amazon a channel on **Home**.
The user's rule: *keep all things like the standard way* — the existing pipelines, no Amazon-only pages or side paths.

Read-only towards Amazon: GETs only (LWA token POST aside). No report is ever requested (`createReport`) without asking.

---

## 1. The shape in one paragraph

Amazon is a **partner** (`Amazon CA`, channel `AMAZON`) fed by an **AMAZON connection** (orders, like a SHOPIFY
connection: partner, cursor, Test, Health, latch) and paid out through an **AMAZON_SETTLEMENT connection** (a
`GatewayIntake`, like AUTHORIZE_NET / PAYPAL). Orders go `getOrders` + `getOrderItems` → `from_amazon()` →
`SourceOrder` → the normal `OrderSync.upsert`. Items are matched by the partner's buyer part (`sales_item_partner_codes`,
already the non-Shopify path of `Catalog.match`). Settlement reports go to `sales_gateway_settlements` /
`sales_gateway_transactions`, and each order's transactions name the order directly (`order_id`), which is what the
Settled rule and the Payments / Settlements lists read. Two facts decide everything Amazon-specific downstream, both
data, not `"AMAZON"` checks: the order's **`fulfilled_by`** (who ships it: NULL = our warehouse via the 940;
`AMAZON` for FBA) and the partner's **settlement mode `MARKETPLACE`** (the marketplace collects the money and pays it
out in settlements).

## 2. Files I will touch

Backend (`sales-api/`):

| File | Change |
|---|---|
| `alembic/versions/sales40_amazon_channel.py` | **new**, the one migration (§4) |
| `app/domain/config.py` | `CHANNELS` + `AMAZON`; `SETTLEMENT_MODES` + `MARKETPLACE`; `CONNECTION_KINDS` + `AMAZON`, `AMAZON_SETTLEMENT` |
| `app/domain/orders.py` | `SOURCE_TYPES` + `AMAZON`; `FULFILLED_BY = ("AMAZON",)` |
| `app/domain/channels.py` | **new**, the one helper for source behaviour (§3): which source types give a subtotal after discounts, which keep their own buyer, … |
| `app/domain/sources.py` | `from_amazon(order, items, *, partner_code, partner_abbrev)` |
| `app/domain/order_rules.py` | `payment_satisfied`: `MARKETPLACE` → satisfied; `qualifies`: + "shipped by the partner (fulfilled_by)" check; `send_940_action`: none when `fulfilled_by` |
| `app/domain/order_status.py` | `StatusFacts.partner_ships` → Pending shows **Fulfilling** "Amazon ships it"; Completed detail "Shipped by Amazon" |
| `app/domain/order_payment.py` | the Python twin of the Settled rule for `MARKETPLACE` (§6) |
| `app/domain/gateways.py` | `GATEWAYS` / `LABELS` + `AMAZON`; `MATCH_METHODS` + `ORDER_ID` (exact) |
| `app/domain/documents.py` | `SYSTEMS` + `AMAZON`; `KINDS` + `AMAZON_ORDER_JSON`, `GATEWAY_REPORT` |
| `app/domain/connections.py` | AMAZON rules (host = `sellingpartnerapi-na.amazon.com`, marketplace id in `inbound_folder`?, see Q3; `secret_name`, partner required, no write); AMAZON_SETTLEMENT as a read-only gateway |
| `app/core/customer_tree.py` | `CHANNELS["AMAZON"]` → the customer-tree channel (Q4) |
| `app/integrations/amazon.py` | **new**: LWA token (kept in memory, never logged), `orders_page`, `order_items`, `reports`, `report_document` (gzip), `test`; allow-list of requests like paypal.py; 429 → `AmazonThrottled(retry_after)`; 401/403 on token → `AmazonAuthFailed`; strips nothing PII because none comes (no PII role) but keeps only listed keys |
| `app/services/intake/amazon_intake.py` | **new** `AmazonIntake` (§5) |
| `app/services/intake/amazon_settlements.py` | **new** `AmazonSettlements(GatewayIntake)` (§6) |
| `app/services/intake/cycle.py` | dispatch `AMAZON` → `AmazonIntake`, `AMAZON_SETTLEMENT` in `self.gateways` |
| `app/container.py` / `app/runtime.py` | wire `HttpAmazon` and the two intakes (as PayPal is wired) |
| `app/services/config/connections.py` | `DEFAULT_MINUTES` (AMAZON 15, AMAZON_SETTLEMENT 360); `reset_cursor` kinds; `test()` branch |
| `app/services/system/problems.py` | `AMAZON_FETCH_FAILED`, `AMAZON_AUTH_FAILED` (as the Shopify pair) |
| `app/services/orders/orders.py` | `Catalog.match` returns the partner code's **unit** too; `plan_lines` uses it when the line has none; `review_reasons` skips the ship-to address check for `fulfilled_by` orders (no 940 needs it); `_HEADER_COLUMNS` + `fulfilled_by`; Shipped-by-source step (§5.4) |
| `app/services/inventory/stock.py` | the "Shipped without our 945 → out of Radiant" rule: `Order.fulfilled_by IS NULL` |
| `app/services/outbound/outbound.py` | `eligible_clause` (SQL twin of `qualifies`): `Order.fulfilled_by IS NULL` |
| `app/models/orders.py`, `app/models/config.py`, `app/models/gateways.py` | the new columns / constraints (§4) |
| `app/models/invoices.py` | Settled SQL for `MARKETPLACE` (§6) |
| `app/models/payment_list.py`, `app/models/settlement_list.py` | a transaction linked to an order (`order_id`) is matched: shown with its order, no "In the gateway, not in Shopify"; counted in Matched |
| `app/services/system/sales_measures.py` | `goods_value` by the helper's "subtotal source" instead of `ONLINE` (§3 #1) |
| `app/schemas/*` (partners, connections, orders, item partner codes, settlements) | the Literal types follow the domain tuples (a test pins them) |
| `app/scripts/setup_amazon.py` | **new**: partner + buyer parts + the two connections through the services (§7) |
| `app/scripts/read_amazon_history.py` | **new**: the order history (§8) |
| `app/scripts/import_amazon_settlements.py` | **new**: settlement flat files from Seller Central, same parser (§8, Q6) |
| `tests/…` | §9 |

Frontend (`sales/`): partner channel / settlement-mode labels (`partnerSchema.ts`, `partnersApi.ts`), connection kinds
(`connectionsApi.ts` `KIND_LABEL` + the gateway/store descriptors, `ConnectionChecklist.tsx` test result), item partner
codes form/column **Unit**, `SettlementDetail` (subtitle for Amazon; a **By type** tab when the settlement has a
breakdown), payments method label, help/guide texts (§10). `platform-ui/` untouched.

## 3. The `"SHOPIFY"` checks (59) — what changes

Only the checks an Amazon order or settlement actually passes through change. Everything that is the Shopify API
(fulfilments, tracking, close, barcodes, finance, transactions, `financial_status`, archive), the 945 / 940 path
(Amazon never gets there) or a one-off script stays as it is.

**Turned into a property / the one helper** (`app/domain/channels.py` or the two order/partner facts):

| # | Where | Meaning | Becomes |
|---|---|---|---|
| 1 | `sales_measures.py:27` `ONLINE` in `goods_value` | the source gives a subtotal after discounts, before shipping/tax | `channels.SUBTOTAL_SOURCES` (SHOPIFY, AMAZON). Amazon's subtotal = Σ ItemPrice − Σ PromotionDiscount |
| 2 | `sales_overview.py` / `rollup.py` `online` (Online store section, first-order buyers) | **our own online store** with buyers | stays Shopify-only via `channels.OWN_STORE_SOURCES`; Amazon is a channel row, not "Online store" (Q5) |
| 3 | `models/invoices.py:164,174` Settled / Waiting / net-zero | the order is paid through gateways we read | split: Shopify branch as now; **`MARKETPLACE`** branch (partner settlement mode) — §6 |
| 4 | `order_rules.payment_satisfied` (not a "SHOPIFY" string, but the same question) | payment collected before shipping | `MARKETPLACE` → satisfied (Amazon collected it) |
| 5 | `qualifies` / `eligible_clause` / `send_940_action` | may get a 940 | + `fulfilled_by IS NULL` |
| 6 | `stock.py` order_line rule | shipped from Radiant without a 945 | + `fulfilled_by IS NULL` |
| 7 | `orders.review_reasons` → `address_problem(ship_to)` | the 940 needs a full ship-to | skipped when `fulfilled_by` |
| 8 | `orders.py:203` `from_title` / `Catalog.match` | how a line finds its item and unit | Amazon uses the existing non-Shopify branch (buyer part); the unit comes from the partner code (§4) |

**Left as they are** (Amazon never passes, or it is Shopify's API): `orders.py:119,164,437,504` (Shopify SKU/barcode,
recheck unit), `_archive_and_cancel` archive part (Shopify archive; the cancel part above it already applies to every
source), `customer_tree.py:177` (`_buyer`: Amazon gives no buyer — Q5), `order_columns.py:37`, `lots.py:74`,
`later_part.py:171`, `domain/later_part.py:68`, `outbound.py:252,535`, `shadow.py:173,345`, `shipments.py:*`,
`returns_944.py:40`, `order_views.py:265,799,802`, `health.py:92`, `payment_list.py:194` (Shopify "paid, no payment"),
`shopify_finance.py:82`, `shopify_intake.py`, `sources.py:138`, all `app/scripts/*` Shopify/Zoho scripts.
**Literal lists that only gain a value**: `domain/config.py:7,12`, `schemas/partners.py:15`, `schemas/connections.py:14`,
`domain/documents.py:4`, `domain/orders.py:3`, `connections.py:48,206,237`, `domain/connections.py:45,52` (+ AMAZON
alongside, not instead), `models/config.py` `ck_sales_connections_partner_shopify_only` (§4).

## 4. Migration `sales40_amazon_channel` (one; down_revision `sales39_table_settings`; id 21 chars)

Constraints widened (drop + create with the domain tuples):
- `ck_sales_partners_channel` + `AMAZON`; `ck_sales_partners_settlement_mode` + `MARKETPLACE`
- `ck_sales_connections_kind` + `AMAZON`, `AMAZON_SETTLEMENT`
- `ck_sales_connections_partner_shopify_only` → renamed `ck_sales_connections_partner_store_only`:
  `kind IN ('SHOPIFY','AMAZON') OR partner_code IS NULL`
- `ck_sales_orders_source_type` + `AMAZON`
- `ck_sales_documents_system` + `AMAZON`; `ck_sales_documents_kind` + `AMAZON_ORDER_JSON`, `GATEWAY_REPORT`
- `ck_sales_gateway_settlements_gateway`, `ck_sales_gateway_transactions_gateway` + `AMAZON`;
  `ck_sales_gateway_transactions_match_method` + `ORDER_ID`

Columns (all nullable, no backfill — existing rows mean what they meant):
- `sales_orders.fulfilled_by` varchar(20) NULL, CHECK `fulfilled_by IS NULL OR fulfilled_by IN ('AMAZON')`
  — who ships it; NULL = our warehouse through the 940 (every order today).
- `sales_item_partner_codes.unit` varchar(20) NULL — the unit this partner's code is sold in
  (T7-7AH6-4VR4 → CF0092 `CASE` = 6 EA). Used only when the source line names no unit; an 850's UOM still wins.
- `sales_gateway_transactions.order_id` int NULL FK `sales_orders.id` + index — a gateway that names the order itself
  (Amazon's order-id). With `match_method = 'ORDER_ID'`.

No data in the migration (partners and buyer parts are configuration: §7). Downgrade restores every constraint and
drops the three columns (refused if an AMAZON row exists, with a clear message).

## 5. AmazonIntake (orders)

1. **Connection** `AMAZON`: `host` sellingpartnerapi-na.amazon.com, `secret_name` `SALES_SECRET_AMAZON` (reads
   `_CLIENT_ID`, `_CLIENT_SECRET`, `_REFRESH_TOKEN`; names only ever printed), `partner_code` Amazon CA, the
   marketplace id A2EUQ1WTGCTBG2 (where: Q3), Read on, Write off and refused. Test = token + one `getOrders` of 1
   order (`MaxResultsPerPage=1`). A refused token (400 invalid_grant / 401 / 403 on orders) latches, task raised
   urgent; Health shows the latch like any connection.
2. **Pass**: NULL cursor reads nothing. `getOrders(MarketplaceIds, LastUpdatedAfter = cursor − OVERLAP (1 h),
   MaxResultsPerPage=100)` oldest first, by `NextToken`. Each page stored as `AMAZON_ORDER_JSON` (identical bytes
   once); each order's items read only when the order is new or its `LastUpdateDate` differs from
   `source_updated_at` (the boundary/unchanged order costs nothing), and stored with its page document.
   Each order upserted in its own unit (`isolated`), as Shopify.
3. **Rate limits**: a 429 (or `x-amzn-RateLimit-Limit` exhausted) stops the pass cleanly — status `throttled`, cursor
   advanced only to the last `LastUpdateDate` fully committed *below* any failed order (never past a gap), next pass
   resumes from there. A per-pass budget (e.g. 15 `getOrders` pages, 60 item reads) keeps a pass short; items calls
   spaced ≥ 2 s. `Retry-After`/backoff honoured inside a pass only for short waits (≤ 10 s).
4. **Mapping** `from_amazon` → `SourceOrder("AMAZON", …)`: source_order_id = number = AmazonOrderId; order ref
   `AMZ-<id>` (partner abbrev); order_date = PurchaseDate (Toronto day); currency OrderTotal.CurrencyCode or CAD;
   ship_to {city, province (StateOrRegion), zip, country} only; contact empty; `shipping_method`
   ShipServiceLevel; subtotal = Σ ItemPrice − Σ PromotionDiscount; tax Σ ItemTax; shipping Σ ShippingPrice;
   discount Σ PromotionDiscount; total = OrderTotal (None when cancelled); `fulfilled_by` = AMAZON when
   FulfillmentChannel = AFN (MFN → NULL: it would go the 940 way and stop in Review for its address);
   `source_cancelled_at` = LastUpdateDate when OrderStatus = Canceled (→ Cancelled, as a Shopify cancel);
   lines: line_no = OrderItemId (as Shopify uses line id), quantity = QuantityOrdered, unit None,
   unit_price = ItemPrice / QuantityOrdered, identifiers {buyer_part: SellerSKU, asin, title}; a line with
   QuantityOrdered 0 excluded. updated_at = LastUpdateDate.
5. **Shipped by Amazon**: after the upsert, an order with `fulfilled_by` and OrderStatus Shipped (PartiallyShipped
   stays Pending) goes Pending → **Shipped** through the machine (already allowed: `SHIPPED_WITHOUT_OUR_940`), reason
   "shipped by Amazon", lines' `shipped_ea` = QuantityShipped × factor. Invoice is Not Required (partner invoice
   method NONE) → the order is **Completed**, Detail "Shipped by Amazon". Pending/Unshipped shows **Fulfilling**,
   Detail "Amazon ships it". No 940, no Radiant, no Shopify write can ever start (§3 #5, #6).
6. **Refunds**: the Orders API does not show them; they come with the settlement (refund transactions linked to the
   order, §6). Order lines are not changed by a refund after shipping (as a Shopify refund after the 940).
7. Unknown SKU → Review with the standard task (the non-Shopify `Catalog.match` path: "item not in the Item Master
   (buyer_part=…)"). Historical orders never raise tasks (as today).

## 6. AmazonSettlements (GatewayIntake)

- Connection `AMAZON_SETTLEMENT` (same secrets, no partner). `read()`: list
  `GET_V2_SETTLEMENT_REPORT_DATA_FLAT_FILE_V2` reports with `createdSince = cursor − OVERLAP` (Amazon lists ~90 days),
  each `DONE` report's document (gzip handled) stored as `GATEWAY_REPORT` (bytes as received), then parsed.
  Cursor = latest report `createdTime` read whole. Reports of a settlement already read with the same sha are skipped.
- Parse: first row = summary (settlement-id, start, end, deposit-date `DD.MM.YYYY HH:MM:SS UTC`, total-amount,
  currency). **Refused unless Σ lines == total-amount** (stored, not applied, error logged and raised).
- `sales_gateway_settlements` row: gateway AMAZON, external_id settlement-id, settled_at = deposit-date, state
  "Deposited", currency, sales = Order ItemPrice + Order Promotion, refunds = −(Refund ItemPrice + Refund Promotion),
  fee_amount = −(ItemFees + ServiceFee + FBAFees), net = total-amount, raw = summary + `breakdown`
  [{transaction_type, amount_type, amount_description, amount, count}] + `notes` (other-transaction lines in words, as
  PayPal's notes) → **By type** tab / "Other events" fact on the existing Settlement record.
- `sales_gateway_transactions`: one per (settlement, order-id, transaction-type, shipment-id/adjustment-id): kind
  sale (Order) / refund (Refund), amount = its principal + promotion (positive), fee_amount = its ItemFees,
  settled true, submitted_at = posted-date-time, invoice_number = order-id, `order_id` = the Sales order with
  (Amazon CA, order-id), match_method ORDER_ID; plus one `other` row per non-order line (ServiceFee, FBAFees,
  reimbursements: key = settlement + line number). external_id ≤ 64 chars. `details_read_at` = read time (all
  details come with the report). Upsert by (gateway, external_id) with `apply_changes` (no audit row when unchanged).
- Linking: transactions with no order yet (order not read yet / before 2024-12-19) are re-linked on every pass
  (`match()` override: `order_id IS NULL` + the order now exists) — the base's Shopify matching is not used.
- **Settled** (`MARKETPLACE` partner): Settled when the order has ≥ 1 sale transaction linked in a settlement
  (an Amazon settlement report exists only once deposited); date and reference = the latest such settlement's
  ("Amazon settlement 28131694481"), exactly like the derived Settled today. Not needed: cancelled (as now),
  historical (as now, unless the settlement proves Settled). Otherwise Not settled. No "Waiting for the gateway"
  (Amazon has no undeposited stage we read). The manual mark still wins.
- Payments list: Amazon order transactions show as rows **with their order** (method "Amazon", issue none);
  unlinked ones keep the existing "In the gateway, not in Shopify" issue (wording generalised to "…not in Sales"?
  — Q8). Settlements list: Matched = Σ linked transactions; Unmatched counts unlinked sale/refund.

## 7. Setup data — the standard way (Q1)

Partners, buyer parts and connections are configuration a person makes on Configuration pages; no migration has ever
inserted one. `app/scripts/setup_amazon.py` (dry run default, `--apply`) makes them **through the same services the
pages call** (audited as the system with a reason, versioned, customer tree filing as for any partner), idempotent:
- partner `AmazonCA` "Amazon CA", abbrev `AMZ`, channel AMAZON, settlement MARKETPLACE, sending AUTOMATIC (unused),
  delay 0, invoice NONE, dc routing off;
- buyer parts: RN-60MN-OSI8 → CF0092 EA; T7-7AH6-4VR4 → CF0092 CASE; NF-A1WB-VM03 → CF0093 EA; FS-F95S-RCD1 → CF0102
  EA; 8Z-85L0-QSC8 → CF0103 EA (70-0LRZ-K3CX left out: reimbursement rows only); editable afterwards under Items →
  partner codes;
- connections "Amazon CA" (AMAZON) and "Amazon settlements" (AMAZON_SETTLEMENT), Read on, **cursor NULL** (nothing
  is read until a person sets the start, as every connection).

## 8. History

- **Orders** `app/scripts/read_amazon_history.py` (dry run default; `--apply` needs automatic runs off and the shadow
  run off, as `read_shopify_history`): weekly `PurchaseDate` windows **newest first** (user 2026-12-17: recent
  orders show in Orders and Home first), from now back to `--from` 2024-12-19, through the same `from_amazon` +
  `OrderSync.upsert`, every order **historical**, problems counted not raised, nothing sent. The dry run reads the
  newest pages. Resumable: each window read whole is noted in the oplog (context `through_down`), and the next
  `--apply` goes on below the oldest one; an earlier oldest-first run's notes (context `through`) are ignored (it
  starts from now; upserts are idempotent). Throttling waits (≈1 page/min, items 0.5/s): ~15 k orders ≈ 8–9 h.
  Afterwards the AMAZON connection's cursor is set to the first run's `started_at` (printed as `next`), so nothing
  changed during the history is missed.
- **Settlements**: the reports API lists ~90 days (6 reports). Older: Q6.

## 9. Tests (FakeAmazon, no network; throwaway container + separate test DB)

Must-have: (a) an Amazon (fulfilled_by AMAZON) Pending order **never queues a 940** — `qualifies`, `eligible_clause`,
`queue_due`, `send_940_action` all refuse; (b) the stock sync **writes no** order_line move for a Shipped Amazon order
with no 945. Also: `from_amazon` mapping on trimmed real fixtures (fake cities/postal codes); unknown SKU → Review;
case-of-6 = 6 EA; Canceled → Cancelled; Shipped → Shipped/Completed, "Shipped by Amazon"; 429 mid-pass → status
throttled, cursor not past the gap, next pass resumes; latch on refused token; settlement parse: Σ lines == total
(and a mismatched file is refused); settlement → Settled for its orders, unlinked → Unmatched; Payments / Settlements
rows; migration up/down test like `test_migration_sales39`; Literal-vs-domain pins; customer tree filing.

## 10. Help / guide layer

Partners help (channel AMAZON, settlement MARKETPLACE), Connections (the two kinds, what they read, where secrets go),
Orders status glossary ("Fulfilling — Amazon ships it", "Shipped by Amazon"), Payment (Settled for marketplace
orders), Settlements + Payments page help (Amazon: one settlement every 14 days, fees per order, by type),
`EMPTY_TEXT.settlements`, Item partner codes (Unit), Home (Amazon as a channel). Derived where possible (labels from
the domain tuples), not written twice.

## 11. Open questions (my recommendation first)

1. **Setup**: create partner/buyer parts/connections by `setup_amazon.py` through the services (recommended), or the
   user makes them on the pages from a checklist?
2. **Two connection kinds** `AMAZON` (orders) + `AMAZON_SETTLEMENT` (gateway), sharing `SALES_SECRET_AMAZON*`
   (recommended: same split as Shopify vs PayPal; each its own cursor/schedule/latch) — the brief said one kind
   AMAZON; one kind would need a second cursor column.
3. Where the marketplace id lives on the connection: a new nullable `marketplace_id` column (clean) or reuse an unused
   text field (no column). Recommend: constant per host+partner in code for now (`A2EUQ1WTGCTBG2`, Amazon.ca only),
   column when Amazon US comes.
4. Customer tree: Amazon CA under the existing **Online D2C** channel (recommended: no new seeded node) or a new
   "Marketplace" channel node (needs a seeded node in the migration).
5. Home: Amazon as its own channel row and in the totals (yes); in the **Online store** section (buyers, new buyers,
   cities)? Recommend **no** — that section is our own store; Amazon gives no buyer. Goods value uses Amazon's
   subtotal (after promotions) as for Shopify.
6. Settlement history before the ~90 days the reports API lists: (a) the user downloads the flat files (V2) from
   Seller Central → Payments → All statements and `import_amazon_settlements.py` reads them with the same parser
   (recommended: exact, same format); (b) rebuild from the Finances API (`financialEventGroups` +
   `listFinancialEventsByGroupId`) — different shape, approximations; (c) request old reports (`createReport`) —
   needs your OK, and Amazon may not serve them.
7. Order history speed: `getOrders`+items ≈ 8–9 h throttled. Alternative: one `GET_FLAT_FILE_ALL_ORDERS_DATA_BY_ORDER_DATE_GENERAL`
   report per month (needs `createReport` = your OK). Recommend the slow read-only way.
8. Payments list wording "In the gateway, not in Shopify" for an unlinked Amazon transaction → "…not in Sales" for
   every gateway, or keep Shopify's text and add one for Amazon? Recommend one generic text.
9. Refunds after shipping: shown in Settlements/Payments linked to the order; should Home's goods value subtract
   Amazon refunds like Shopify's refunded lines? Recommend later (P2), noted in help.
10. `shipped_ea` from Amazon's QuantityShipped (so Sales by group's Shipped EA counts Amazon) — recommend yes.

## 12. dev2 steps (Phase 2, in this order; the coordinator runs them — the agent never touches dev2)

dev2 runs `/srv/uniops/uniops-amir` live (container `uniops-dev2_sales_api`). The new columns break dev2 at save time
until the migration has run, so steps 1–2 go together.

1. **Backup** dev2's Sales tables (as for every migration), then merge `feat/sales-amazon` into the live tree.
2. **Migrate at once**: `docker exec uniops-dev2_sales_api alembic upgrade head` → `sales40_amazon_channel`. Check
   `alembic current` says sales40 and the Orders / Settlements / Payments lists read. (Downgrade refuses once any
   Amazon row exists.) The frontend container picks up the new `sales/src` by itself (no shell change).
3. The server's environment has `SALES_SECRET_AMAZON_CLIENT_ID`, `_CLIENT_SECRET`, `_REFRESH_TOKEN` (names only;
   already on dev2 per the read test of 12-17).
4. **Setup**: `docker exec uniops-dev2_sales_api python -m app.scripts.setup_amazon` (dry run: reads what it would
   make), then `… setup_amazon --apply`. Both connections come with Read on, Write off and **no cursor**.
5. Connections → each Amazon connection → **Test connection** (read-only: orders lists one order, settlements one
   settlement report).
6. **Automatic runs Off** and the shadow run off (the history script refuses otherwise).
7. **Order history**: stop any earlier (oldest-first) run first. `… python -m app.scripts.read_amazon_history` (dry
   run: the newest pages), then `… read_amazon_history --apply` (newest first, from now back to 2024-12-19; ≈ 8–9 h,
   waits out Amazon's limits; stop and run it again to go on — it resumes below the oldest window it noted). Every order is historical: no 940, no task; stock as for any source (FBA none, seller-shipped from Radiant).
8. Set the **Amazon CA** (AMAZON) connection's cursor to the `started_at` the history run printed (its `next` says
   so; the first newest-first run's start, carried by every resumed run) (Reset cursor).
9. **Old settlements**: download the flat files V2 from Seller Central (Payments → All statements) for the deposits
   older than 90 days; `… python -m app.scripts.import_amazon_settlements /path/to/files` (dry run: parsed and added
   up), then `--apply`. (The files must be inside the container, e.g. copied with `docker cp`.)
   Without the files (user 2026-12-21: take the old orders as settled): `… python -m
   app.scripts.settle_old_marketplace_orders AmazonCA --before <first day whose shipped orders are all in a settlement>
   --settled-on <the payout before the first one in Sales>` (dry run), then `--apply`. It is the Mark settled mark
   (reference "Assumed settled", no amount); Undo settled takes it off.
10. Set the **Amazon settlements** connection's cursor to 89 days ago (what the Reports API still lists; a settlement
    also imported from a file is applied again with no change).
11. **Automatic runs On**. Orders, Settlements, Payments and Home show Amazon on the next cycle.
