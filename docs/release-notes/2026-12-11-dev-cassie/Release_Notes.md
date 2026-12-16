# UniOps release notes: dev/cassie up to f7f71698

Prepared by Cassie, 2026-12-11. Details behind every point are in `Admin_Report_List.md` (sections given in brackets).

## 1. Scope

- **Branch:** `dev/cassie` (server folder `/srv/uniops/uniops-cassie`, test site dev4).
- **Range:** `70b520cc` (main as of 2026-11-19) to **`f7f71698`** (2026-12-11), 149 commits. Nothing is pushed yet.
- **Not included:**
  - All-module fix batches 6, 7, 8 and 12. They are still being tested and are not committed. Files that are not committed in the working tree are not part of the release.
  - ISS-0160 (parked, not committed).
  - Approval delegation by document type (a separate patch, waiting for the admin).
- **What it contains:**
  - AI Assistant split into its own service, with fixes and the calculation feature (section 1).
  - EPMS / Portal fix batches (section 6 questions, EPMS PRD file).
  - Portal UI and theme fixes, and Shell rules: buttons, Enter key, dialogs, detail headers, table headers (section 7).
  - Document numbers never reused (section 7).
  - OA fixes (section 8).
  - All-module fixes from the 2026-12-10 full test (section 9).

## 2. Release steps (in this order)

1. **Merge main into the branch and test.** After merging, run the epms-api suite in full twice: on main alone and on the merged code. The merged code must have no failure that main does not have. Known failures before this work:

   | Service | Known failures |
   |---|---|
   | epms-api | about 79–81 failed + 35 errors (environment and test order) |
   | finance-api | 1 |
   | mrp-api | 3 |
   | expense-api | 5 |

   Also run the suites of the other changed services (step 3). There is no CI.
2. **Database migrations.** Both only add a new table, and no existing row is changed:
   - finance-api **0045** `finance_number_counters`: an empty table.
   - expense-api **0015** `expense_number_counters`: seeded from the existing claim numbers and the Data Maintenance delete log.

   Run both **before** the new finance-api / expense-api start, because the shared numbering package uses these tables.
3. **Rebuild and deploy.**
   - **All 8 front ends**, because the shared `packages/shell` changed: EPMS, Portal, OA, VMS, Finance, Booking, MRP, Inventory.
   - **Back-end services that changed:**
     - epms-api, approval-api, budget-api, finance-api, expense-api, mdm-api, mrp-api, vms-api, booking-api, inventory-api, identity-api, file-api
     - assistant-api (new service)
   - **Shared packages inside images:**
     - `packages/assistant-query`: epms, budget, mrp, mdm, finance, expense, assistant.
     - `packages/numbering`: epms, finance, expense.
     - The Dockerfiles already install both. **expense-api is now built from the repository root** (`docker-compose.prod.yml` changed accordingly).
4. **Release these together.** file-api, epms-api, expense-api, vms-api, finance-api, booking-api and the Booking front end must go out in the same release. file-api now accepts only short-lived module service tokens (ISS-0312), so if only some of them are released, attachment download and delete fail in the rest. On production, file-api runs on a separate server: **its JWT secret must match the other services'.**
5. **AI Assistant service (optional second stage, off by default).**

   Stage 1: with all switches off, nothing changes for users.

   To turn it on:
   1. Set `ASSISTANT_ANSWERS_ENABLED=true`.
   2. Build, push and pull with `--profile assistant`, then start assistant-api (port 8014) with `--profile assistant up -d assistant-api`.
   3. Set `ASSISTANT_UPSTREAM=assistant-api:8014` and recreate `edge`. In LAN mode without edge, set `ASSISTANT_API_URL` on epms-api instead.

   Full steps are in `Assistant_Split_Handover_Notes.md` section 4.

## 3. Going back

- **Assistant:** clear `ASSISTANT_UPSTREAM` and recreate `edge` (or clear `ASSISTANT_API_URL` on epms-api). The old Assistant in epms-api answers again, and no data is lost.
- **Code:** redeploy the previous images. The two migrations only add new tables, so the previous code should not be affected by them. This was not tested on a rollback.

## 4. After release

1. **AI Assistant:** walk `Assistant_Split_Production_Spot_Check_List.md`. The model's wording can only be checked on production, because the test site has no AI key.
2. **Attachments:** in EPMS, OA, VMS, Finance (bank documents) and Booking (room images), open or download one file per module. This checks the file-api service tokens and the JWT secret.
3. **Numbering:** create a test document in EPMS, Finance and OA. Each should get the next number, with no reuse.
4. **Front ends:** a quick look at each module, especially the forms (Enter key, dialogs, detail headers) and list tables.
5. **Tracker:** the fixed issues are all **To verify**, and each fix comment says how to verify it. The test colleague retests them on production.

## 5. Not done on production yet / please check

- The production build itself was not run; images were built and tested on the test site dev4 only.
- Production database grants: mrp-api now also reads `boms`, `bom_lines` and `nc_bom`. All services use the same database user in `docker-compose.prod.yml`, so no grant should be needed, but this was not checked on production.
