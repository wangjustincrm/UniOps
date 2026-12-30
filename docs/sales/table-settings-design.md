# Table settings: lists that follow their own work (design, final)

Status: **final, ready to implement**, 2026-12-16. It takes in review 1 (18 findings), review 2 (5 changes; reviewer: "once these five are made, it is ready to implement") and the controller's checks on dev2. Nothing has been built yet.

## 1. Problem: what dev2 really shows

On the Invoices list, the user selected 5 invoices and pressed **Send**:

| Time (UTC) | What happened |
|---|---|
| 14:18:37 | The server queued them (invoice status **Queued**, `sales_outbox` rows written). |
| 14:18:38 | The page re-read the list once. The invoices were still Queued. |
| 14:19:02 | The outbox sent them (`finished_at`, run by the 1-minute system job; dev2 uses the default `scheduler.system_minutes` = 1). |
| after | The page never read the list again. The user saw "Queued" until they reloaded. |

Draft 1 said the send took 15 minutes. That was wrong: 14:34 was the row's lease time (`next_attempt_at`), not its send time.

**Sending is already fast, within about a minute. The fault is only that the screen does not follow the work.** So draft 1's G3 (wake the outbox right after commit) is dropped, see §7.

**The selection:** it is already cleared after a bulk action that works, through `SchemaForm.onSubmit` → `afterAction` → `RecordActionDialog after` → `SelectionBar onDone={onClear}`. The user's "the selected do not change" means the selected rows' **status** did not change on screen, which is G1. A test assertion is added (§5).

## 2. Goals

1. **G1:** any list or record that shows rows "in progress" keeps reading itself again quietly until the work ends, then stops.
2. **G2:** what "in progress" means for a table is a **table setting**: a default in code, an override saved on screen by an administrator, stored as versioned JSON and checked against the table's fields, like Views.
   - The document has room for more table settings later (row colours, default page size, …). Only `live` is built now.

**Not in this round:** server push or websockets; per-user table settings (Views cover per-user state); waking the outbox immediately.

## 3. What already exists, and is reused rather than rebuilt

- **`ListPage` polling:** `ListPage` already takes `refetchInterval?: (rows) => number | false` (ListPage.tsx:111). It already polls only while its page is active, so kept-alive hidden tabs don't poll (`usePageActive`, ListPage.tsx:177-186), and not while the browser tab is hidden (`refetchIntervalInBackground: false`).
- **Other hooks:** `useRecord`, `useRows` and `useLookup` take the same function and apply the same gating (patterns/useRecord.ts).
- **Pages that poll today:**
  - `RunsPage` polls while a run is RUNNING (3 s).
  - `ConnectionSchedule` polls while a run is RUNNING (2 s).
- **Views auto-refresh:** a view has `refresh` ∈ 30/60/300 s, and the record sheet follows its list's tick through `useRefresh` `auto: 'follow'`.
  - **This stays as it is and is a separate thing:** auto-refresh is the person's periodic choice (useRefresh's tick); live polling is TanStack's quiet interval, only while rows are in progress.

## 4. Design

### 4.1 The document (JSON)

```json
{
  "schema": 1,
  "live": {
    "in_progress": [{ "field": "status", "op": "in", "value": ["Queued"] }],
    "every_seconds": 5,
    "stop_after_quiet_minutes": 3
  }
}
```

- **`schema`:** the document's schema version. It is separate from the saved row's optimistic `version`, as Views keeps `state.version` and the row's `version` apart.
- **`in_progress`:** the **view filter grammar** `{field, op, value}`. Rules are combined with OR. Allowed ops:
  - `eq`
  - `in`
  - `null`
  - `not_null`

  Each rule is validated with the list's `filterable` / `field_ops` as `check_state` does (views.py:79-131), **and** the field must be in the row, because the matching runs on the rows on screen.
  - "In the row" means the field is in the service's `read_schema.model_fields`, is in `repo.filterable`, and is not in `repo.gated`.
  - It is **not** `field_meta(...)`. Fields in `meta_hidden` are dropped from `field_meta`, and Orders' `fulfillment_status` / `invoice_status` are in `meta_hidden` (order_views.py:192-193).
  - Gated fields are refused outright: the setting applies to everyone, and a gated field does not exist for some people.
- **`every_seconds`:** integer, range 5..60, default 5. The minimum of 5 bounds the load of many viewers.
- **`stop_after_quiet_minutes`:** integer 1..30, or `null`. Polling stops when the set of in-progress rows has not changed (id → status/version) for this many minutes. A new row entering in-progress restarts the clock by itself.
  - When it stops, the status row says "Still in progress · Refresh".
  - `null` means no cap. It is meant for things that legitimately run long, for example a RUNNING run.
- **Unknown keys are refused on save.** A stored document that no longer fits (a field the list lost, a value no longer in an enum, an older schema) is read as `stale` with its reason, and the code default is used, as `views.is_stale` does.

### 4.2 Defaults in code: on the Repository

`Repository` gains a `table_settings` class attribute next to `enums` and `presets`. A repository without one means no polling, which is today's behaviour.

The checks are split, because a Repository has no read schema (`read_schema` lives on the service):
- **At class definition** (`Repository.__init_subclass__`, like `gated` / `suggestable`, repository.py:126-145): filterable, ops and enum values.
- **In-row:** a guard test over `LISTS`, in the style of tests/test_list_display_only.py, checks every default against its service's `read_schema`.

First defaults (exact values from app/domain/status.py, app/domain/order_status.py, schemas/orders.py):

| Table | `in_progress` | Note |
|---|---|---|
| Invoices | `status in [Queued]` | There is no invoice "Sending" (that is the document's status). |
| Orders | `fulfillment_status in [940 Generated]` OR `invoice_status in [Queued]` | Waiting for the 997 is **not** polled: it can take up to `edi.ack_timeout_minutes` (120). |
| Transfers | `status in [943 Generated]` | "Ready To Send" is moved by the system job within a minute and is covered by the quiet rule. |
| Runs | `status eq RUNNING`, `stop_after_quiet_minutes: null` | Replaces RunsPage's own `refetchInterval`. The prop at RunsPage.tsx:98 is **deleted**; otherwise "explicit prop wins" keeps the old path. |

`ConnectionSchedule` (a lookup, not a list) stays as it is.

### 4.3 Saved overrides: a platform mixin plus one Sales table

This is a change from draft 1. Draft 1 used `sales_settings`. That table is not `Versioned` (last write wins), its registry declares keys up front and seeds them, and its reads swallow the reason a value is bad. Instead:

- **Platform:** `TableSettingsMixin(Audited, Versioned)` with `resource` (unique) and `doc` (JSONB), modelled on `UserViewMixin` (views.py:44-50). It gives the optimistic version, `updated_by_name` / `updated_at` for "Saved by X on date", and audit.
- **Sales:** model `sales_table_settings`. This needs **one migration**, so the user's OK and a dev2 backup come first.
- **Resources:** the registry of resources is the existing `LISTS` (services/config/views.py), the same one Views uses. Resource keys contain "/", for example `config/partners`.

### 4.4 API

- **Routes:** a platform `table_settings_router(service_cls)`, mounted by Sales with a subclass that sets `lists = LISTS` and `write_permission = "sales.config"`. The base has no Sales permission in it.
  - `GET /table-settings?resource=…`: the effective document, the code default, the saved document (with `version`, `updated_by_name`, `updated_at`), and `stale` / `stale_reason`. Needs the list's read permission.
  - `PUT /table-settings?resource=…&version=…`: body `{doc}`, with `version` in the query string as Views does. Optimistic: a stale version gets 409 `entity.stale`. A 422 answer names the bad field or value.
  - The GET answer also carries `candidates`: the fields a rule may use (the in-row rule of §4.1), with their labels, ops and enum values from `repo.enums`. `meta_hidden` fields are included, so the dialog does not depend on /meta.
  - `DELETE /table-settings?resource=…&version=…`: back to the code default, with an audit row.
- **`/meta` of a list gains:**
  - `table_settings`, the effective document;
  - `capabilities.table_settings.allowed`, following the existing `capabilities.export.allowed` pattern (platform/services.py:369-381).

  The frontend reads the flag. platform-ui never holds a permission string.

### 4.5 Frontend

- **`useLiveInterval(live)`:** a hook in platform-ui that returns `(rows) => number | false`. It holds the quiet clock in a ref, keyed by the set of in-progress rows (id → status/version).
  - A manual refresh, or the person coming back to the page, resets the quiet clock, so polling starts again if rows are still in progress.
- **`ListPage`:** `refetchInterval = props.refetchInterval ?? useLiveInterval(meta.table_settings?.live)`. All existing gating stays as it is.
- **`useRecord`:** when its resource has meta and the caller passed no `refetchInterval`, it builds the same thing from the one record.
  - Its `Resource` type gains an optional `meta`.
  - The detail schemas (`InvoiceDetail`, `OrderDetail`, `TransferDetail`) extend the read schemas, so the rule fields are present.
  - It is also used outside sheets, by DeliveryPage.tsx:48 and ReturnAfterShipment.tsx:41 with `ordersClient`. Those pages will also read orders /meta and poll. This is accepted.
- **Status row:** shows "N in progress · refreshing" while polling and "Still in progress · Refresh" after a quiet stop, through the existing list status row and `notices`.
  - There is no spinner in each status cell. ListPage would have to inject into feature-owned columns, and screen readers would announce it on every poll.
- **After saving table settings:** invalidate `['platform-meta', basePath]`, because list meta is cached with `staleTime: Infinity`. Other people pick up the change on their next reload; the dialog says so.

### 4.6 Editing on screen: the entry point

- **Where:** at the foot of the **Views popover** (ViewPicker.tsx), a section headed **"This table"** with one row, **"Table settings…"**. It is shown only when `capabilities.table_settings.allowed`.
- **Help:** a new help/tour id `list.tableSettings` documents the entry point.
- **The dialog:** FormDialog + SchemaForm, not raw JSON:
  - in-progress rules, each a field select (the `candidates` from GET), an op and value(s) (a multi-select for enums);
  - every N seconds;
  - stop after N quiet minutes, or "no limit";
  - "Saved by X on date";
  - **Reset to default**.
- **Stale settings:** the dialog shows the stale reason and offers Reset.

## 5. Tests

**Backend:**
- document validation: an unknown key; a field that is not filterable or not in the row; a bad op or value; out-of-range numbers; schema mismatch;
- stale fallback with its reason;
- the merge into meta;
- the optimistic version (409);
- audit rows on save and on reset;
- permission: a denial test (no `sales.config` → 403, and the capability flag false) paired with an admission test (`sales.config` → 200, flag true);
- a list with no default and no override has `live: null`;
- `__init_subclass__` refuses a bad code default.

**Frontend:**
- `liveInterval`:
  - polls only while rows match;
  - stops after the quiet minutes;
  - restarts when a new row enters in-progress;
  - `null` means no cap.
- ListPage:
  - a kept-alive inactive page does not poll (in `pageActivity.test.tsx`);
  - an explicit `props.refetchInterval` wins.
- RunsPage keeps polling a long RUNNING row.
- The Table settings entry is shown with the capability and hidden without it; save, reset and the stale view work.
- `bulkSend.test.tsx`: after Send, the "Selected records" toolbar is gone.

**Browser (headless playwright image, `--network host`, a throwaway stack):** Send on an invoice; without a reload it shows Queued and then Sent; polling stops.

## 6. Rollout

- **Branch:** worktree /srv/uniops/amir-sales-table-settings, branch feat/sales-table-settings.
- **Migration:** one migration (`sales_table_settings`). Before it is applied: the user's OK and a dev2 backup.
- **Order:**
  1. backend: mixin, router, meta, defaults;
  2. frontend: `liveInterval`, ListPage and useRecord wiring, status row;
  3. dialog and entry point;
  4. RunsPage moves onto the mechanism: its `refetchInterval` prop is deleted.
- **Merge:** into dev/amir after review. No push without the user's "push".

## 7. Decided against, with the reason

- **Waking the outbox right after commit (draft 1, G3):** the send already happens within about a minute on dev2 (§1). Waking it would also have to respect "Automatic runs Off", serialize a second worker with the system job, and add an after-commit hook. That is a lot of risk for under a minute. Revisit only if `scheduler.system_minutes` is ever raised.
- **Storing overrides in `sales_settings`:** see §4.3.
- **A spinner in each status cell:** see §4.5.
- **Wake the whole system job:** too heavy (intake, timeouts, stock sync, a Runs row on every Send).

## 8. Review answers (round 2)

1. **The quiet clock is sound.**
   - A change in the set of in-progress rows restarts it.
   - Only rows on screen are watched, so pagination is fine.
   - After a quiet stop, an action's invalidation restarts polling by itself. Only a manual refresh needed the reset in §4.5.
2. **`useRecord` is in this round.** The single-invoice Send in InvoiceSheet is a main path.
3. **Nothing Sales-specific remains in the base.**
   - The permission comes from the subclass.
   - The model and table come from the business code.
   - The resource registry is `LISTS`.
