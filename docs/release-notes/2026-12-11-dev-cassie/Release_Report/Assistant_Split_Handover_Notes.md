# AI Assistant split: hand-over note

Date: 2026-11-25
Branch: `dev/cassie` (`/srv/uniops/uniops-cassie`, dev4). **Committed only: not pushed, not merged, nothing released. Production has not been touched.**

---

## 1. Summary

The AI Assistant used to run inside epms-api and read every module's tables itself. It now has its own service, `assistant-api`, which holds no business data and no permission rule (only its own two tables: marked questions and usage): each module answers for its own data at `/assistant-data`, under the asker's own token. The panels call the same addresses as before. The old code is still in epms-api and is what runs unless a switch is set, so going back takes one setting.

```
panels
      |  /api/v1/assistant/*   (unchanged)
   Caddy  --(only when ASSISTANT_UPSTREAM is set)-->  assistant-api
                                                          |  /assistant-data/*  (asker's token)
       epms | budget | finance | mrp | mdm | expense (OA rule cards and approval chains)

   Stacks without Caddy (dev): epms-api passes the same paths on when ASSISTANT_API_URL is set.
```

## 2. Commits

37 commits, `a1c01755` to `2f88ad9f`. The main ones:

| Step | Commits | What |
|---|---|---|
| 0–1 | `a1c01755` `fa0e4335` `88d72b0a` | Snapshot tests; shared package `packages/assistant-query` |
| – | `d7f61b45` | ISS-0281 fixed |
| 2 | `cdf8131d` … `bd95ff2c` | `/assistant-data` in five services |
| 3.1–3.6 | `8ba33432` … `093e0e39` | Assistant code separated from data access |
| 3.7 | `855de56c` … `3a95ef0c` | finance, mrp, budget answer their own |
| – | `cdaa3521` `1e4106e2` | Rule book; OA rule cards in expense-api |
| 3.8 | `81c0925b` | `assistant-api` |
| 3.9 | `7a780a68` | The forwarding switch |
| – | `cfee37c7` | A module that is down is named in the reply |
| – | `02b9c404` | Works with EPMS down; Caddy route and production compose, all off by default |
| – | `fea61914` | OA's approval chains from expense-api |
| – | `8414dc6e` | What could not be read is said in the question's language |
| – | `fc23d336` | A module that hangs does not hold up the others' questions; refused arguments are said (independent review) |
| – | `2f88ad9f` | A fault inside a module is no longer passed off as a refused argument: it stays a 500 with its traceback in that module's log, and the reply says that data could not be read (independent review) |

No database migration.
The commits exist on the server only; Cassie keeps a git bundle of them (it needs `70b520cc`).
`origin/main` as known on the server is `70b520cc` (19/11); the GitHub remote could not be read from my account, so please check whether main has changed epms-api's assistant files since.

## 2a. Calculation feature (2026-12-01)

After the split, the calculation feature from the 13/11 meeting (the calculation development plan, `迁移\AI助手计算开发方案.md`; Cassie decided the open questions of its section 6 on 30/11): differences, changes in percent, shares, budget sums, document tax, days overdue and CAD totals are worked out by the server and said with their formula; the model's own figures are taken out of the reply. Requirements: AI Assistant PRD draft §3.12 (AST-055 – AST-061). Three commits on `dev/cassie`, each can be released or left out on its own (a later one needs the earlier ones). The Assistant's files are changed in **both** copies (epms-api and assistant-api, identical as before), so it works whether forwarding is on or off — except CAD totals (commit 3), which need the Assistant service.

| # | Commit | What | Also touches |
|---|---|---|---|
| 1 | `0349d350` | Two periods compared, shares, year on year rounded half up, invoice days overdue (AST-055 – AST-058) | epms-api `models/invoice.py` (`days_overdue`, query only, no migration), `ontology/epms.yaml` |
| 2 | `debf454d` | Budget: available and share used, an extra amount; a document's tax as recorded (AST-059, AST-060) | – |
| 3 | `c5ca6c8f` | Totals in CAD at Finance's rate of each document's date (AST-061) | finance-api: new answer `fx_rates` (behind the same switch as its other answers); assistant-api routes it to Finance |
| 4 | `1e7ac795` | A message of only codes or numbers ("S0102") keeps the conversation's language (ISS-0316) | – |
| 5 | `383d0197` | An amount with tax at the master-data rate, Ontario HST when none is named (AST-062) | EPMS: new answer `tax_codes` (reads MDM's tax codes with the asker's own token, as the PR/PO forms do) |
| 6 | `d2998dd5` | Fixes found on the way: goods receipt numbers only to who may see them (ISS-0289); OA's retired Direct PAs left out (ISS-0290); "budget left" with only an account or a cost centre asks for the other (ISS-0317) | –; no test-site user or data changes (checked read only) |

**Added 2026-12-02:** five more commits, on top of `d2998dd5`.

| # | Commit | What | Also touches |
|---|---|---|---|
| 7 | `bffcd192` | Translation and wording model calls written to the usage records (ISS-0318, AST-OI-11) | – |
| 8 | `29bc96f4` | Shared query engine: read-only and 5 seconds from the first statement (ISS-0319, AST-OI-21) | packages/assistant-query (all services' images need rebuilding) |
| 9 | `a9d821e5` | Portal: no Assistant launcher on the forced Change Password page (ISS-0320, AST-OI-19) | portal (frontend rebuild) |
| 10 | `4aa8da36` | Calculation batches 1–7 and median (AST-063 – AST-067); custom form chains (AST-OI-12); Staff employee data (AST-OI-20) | packages/assistant-query (median); approval-api (`own_chain` on `/workflows/cfm_<code>`); expense-api (answers `oa_policy`, `custom_forms`, `custom_form_process`); finance-api, mdm-api (`employee`, gated on `employee.view`), mrp-api (computed fields, the three entities now name their class) ontologies; assistant-api routes the new answers. No migration; all new fields are query-only |
| 11 | `a8bffc17` | Tests only: golden re-recorded (0 differ; the only answer text changed is the agreement used %) | – |

Checked before committing: every suite of the seven services and the full epms-api suite against the same base, no new failures; golden 0 differ; role check on the test site (throwaway copies of the new code, read only) with System Admin, Requester, Dept Manager, AP and a new TEST HR account — each part answered exactly as far as the old pages let that account see. Two known limits (PRD draft AST-OI-24, AST-OI-25): "days to pay" can take about 5 seconds for a narrow scope (accepted by Cassie); the MRP calculations work only with the Assistant service.

No database migration. Tests: epms-api `tests/test_assistant_calc*.py`; finance-api `tests/test_assistant_answers.py` (fx_rates). The recorded conversations (golden) differ in 141 tests: 136 only because the planner's data description grew (new field and option), 1 only in order, 4 the intended changes; reviewed by Cassie and re-recorded as `8f787c77` (0 differ); commits 4 and 5 came after and do not change them.

## 3. What users will see

| When | Change |
|---|---|
| Merged, all switches off | ISS-0281: a question about what a product is made of no longer errors. And two small permission fixes from step 3.6 (`d1f7cbc2`): the answer about unmatching an invoice no longer names a PA the asker may not see, and the open tasks on a document chain are given only for documents the asker may see. |
| Switched on | Budget answers follow the Budget Dashboard (BUDGET.md BSCOPE-001..003; ISS-0279): a director also sees the departments they direct, the OPM the departments routed to the OPM; inactive cost centres are gone. |
| A service is down | Only its part is missing and the reply says so. With EPMS down, finance, budget, MRP, master data and OA questions are still answered (through Caddy). |

### For your decision: decided while you were away

| In the proposal (13/11) | What was done | If you disagree |
|---|---|---|
| Section 4: keep the Assistant's budget scope **unchanged**, you decide whether it should match the Budget Dashboard | It matches the dashboard (ISS-0279), **once switched on**; today's Assistant is unchanged | A small change in budget-api (`app/core/assistant_ontology.py`, `services/budget_variance.py`) should put the old scope back (not tried) |
| Section 3: no behaviour change | Also ISS-0281 fixed, and a reply that says which module could not be read | Each is its own commit (`d7f61b45`; `cfee37c7`, `02b9c404`, `8414dc6e`) |
| Section 5: one separate release | Two stages (section 4 here), each small | They can be done in one evening |
| Section 9: the calculation feature after the split; ASSISTANT.md | Calculation feature built after the split, in its own commits (section 2a); ASSISTANT.md not started | Each commit can be left out (section 2a) |
| "Only assistant-api calls the model, one copy of the rules, change the Assistant = deploy assistant-api" | True once the old code is removed from epms-api (kept as the way back) | – |
| "Each module uses its own page rules" | True for EPMS, Budget and OA. Finance, MRP and master data keep the Assistant's own keys (view_finance, mrp.report.view), checked in those services, which is stricter than some page endpoints | To be unified or not is yours to decide |

## 4. Release

Two stages, so a problem in either is easy to place.

**Stage 1: code out, switches off**
1. Merge and build all images. `packages/assistant-query` is now installed in epms, budget, mrp, mdm, finance and expense images (Dockerfile, requirements: pyyaml).
2. **expense-api is now built from the repository root** (`docker-compose.prod.yml`: `build: { context: ., dockerfile: expense-api/Dockerfile }`). The build steps were run in a throwaway container and the image was built on dev4; the production build itself was not run.
3. Behaviour as in the first row of section 3.

**Stage 2: assistant-api on**
Everything is in `docker-compose.prod.yml` and `Caddyfile` with defaults that change nothing.
1. In the release environment set `ASSISTANT_ANSWERS_ENABLED=true`, recreate epms-api, budget-api, mrp-api, finance-api, expense-api.
2. **Build, push and pull with `--profile assistant`**: the plain `docker compose build / push / pull` of DEPLOYMENT.md leaves a service with a profile out.
3. Start the service: `--profile assistant up -d assistant-api` (image `uniops-assistant-api`, port 8014, not published). It takes `ASSISTANT_ANTHROPIC_API_KEY`, as epms-api does today. Wait for healthy.
4. Set `ASSISTANT_UPSTREAM=assistant-api:8014` and recreate `edge` (`--profile edge`). Caddy then sends `/api/v1/assistant/chat`, `schema`, `query`, `export`, `saved` there and everything else to epms-api as before.
5. Walk `Assistant_Split_Production_Spot_Check_List.md` (Cassie does this).

In LAN mode (no `edge`), set `ASSISTANT_API_URL=http://assistant-api:8014` on epms-api instead; then epms-api down means no assistant, as today.

mrp-api now reads `boms`, `bom_lines` and `nc_bom` (recipes are answered there). In `docker-compose.prod.yml` every service uses the same database user, so no grant should be needed; the production database itself was not checked.

## 5. Going back

Clear `ASSISTANT_UPSTREAM` and recreate `edge` (or clear `ASSISTANT_API_URL` and recreate epms-api; measured on dev4: 14 seconds). The old assistant in epms-api answers again. Marked questions and usage records are in the same tables either way, so nothing is lost.

## 6. What was checked

| Check | Result |
|---|---|
| epms-api suite | No new failures against the baseline (77–78 failed, 35 errors before and after). Run in full on `8414dc6e`; for the two commits after it (three assistant files in epms-api) its assistant tests and the 190 below |
| Other services | Same failures as baseline or none |
| 190 chat tests recorded before the split | 0 differ, in process and over HTTP |
| dev4, real data, read only | about 9200 comparisons, 25 users: only the budget scope differs |
| Old vs new assistant on dev4, a model answering by rule | on `8414dc6e`: 22 users × 117 questions: in 2467 of 2574 the reply and all requests to the model (4102 in all) are the same to the letter; the other 107 are the budget scope. Three OA chain questions carry two fewer evidence fields, the text being the same |
| Live endpoints with forwarding on | 300 requests, 120 workbooks cell by cell: one expected difference |
| Each service stopped in turn, EPMS through a throwaway Caddy with this Caddyfile's block | As in section 3 |
| Each of six modules hung (paused) in turn | An unrelated question waits 3 s once, then as usual for 15 s; the module's own questions say it cannot be read. Two exceptions: a budget question while finance hangs 10 s (budget-api's own timeout), an OA question while OA hangs 8 s |
| Database connections held while the model answers, 10 questions at once | old 10, new 0 |
| Speed, without the model | median 297 → 371 ms, 95th percentile 672 → 866 ms |

**Not checked:** the model's own wording (the test sites have no key; `Assistant_Split_Production_Spot_Check_List.md` is the list to walk on production); production settings and the production build; "what should I do now" was compared in tests only.

## 6a. Before every release: tests to run by hand

There is no CI; these hold the contracts between the services.

| When | Run |
|---|---|
| **This release, after merging with main** | epms-api in full, on main alone and on the merged code: no failure that main does not have. Not run in full since `8414dc6e`; about 30 min each |
| Anything in the Assistant changed | epms-api `tests/test_assistant_*.py`, `test_oa_rules.py`, `test_rule_registry.py`; assistant-api `tests/` (all of it). `test_boundary.py` compares the two copies of the 20 files and needs both folders mounted |
| A module's `/assistant-data`, ontology file or rule card | That service's `tests/test_assistant_data.py` and `tests/test_assistant_answers.py` (expense: `test_assistant_answers.py`), and epms-api `test_assistant_rule_book.py` |
| `packages/assistant-query` | All of the above, **and rebuild seven images**: epms, budget, mrp, mdm, finance, expense, assistant |
| A permission key or row scope | epms-api `test_assistant_scope_snapshot.py` (35 role combinations, list pages against the Assistant), budget-api `test_assistant_data.py` |
| Wording, planner, or anything a reply depends on | `ASSISTANT_GOLDEN=check pytest -p tests.assistant_golden <assistant tests>` in epms-api, and again with `-p tests.assistant_over_http`: 0 differ expected |

Failures known before this work (not caused by it): epms-api 78 failed + 35 errors, finance 1, mrp 3, expense 5.

## 7. To know

- **Endpoints open once deployed:** `/assistant-data/schema`, `/query`, `/export`, `/near-numbers`, `/definitions` need a login and apply the same permission keys and row scopes as `/assistant/query` and `/assistant/export` today; `/definitions` names entities and fields, no data. `/assistant-data/answer/*` is 404 unless `ASSISTANT_ANSWERS_ENABLED`.
- **Two copies until the old code is removed (change them together):** 20 assistant files (epms-api and assistant-api; `assistant-api/tests/test_boundary.py` lists and compares them), `knowledge/rules/oa.yaml` (epms, expense), the budget / finance / mrp / mdm ontology files (epms and each service), `report_budget_plan_vs_actual.yaml` (epms, budget), `plan_view.py` and `producible_view.py` (epms, mrp).
- **Later, after it has run well:** remove the old assistant from epms-api and those copies.
- **Optional:** users, departments, cost centres, role permissions and "who is asking" are still served by epms-api; they belong to Portal (identity-api). Not moved on purpose: identity-api carries everyone's login.
- With Caddy in front, an assistant-api that is down shows as a network error in the panel (no CORS headers on Caddy's own error page); the modules are not affected.
- **Two waits when a module is slow, left as they are (independent review):**
  - One quick read (schema, definitions, rule book, who is asking) slower than 3 s marks that module as not answering for 15 s, for everyone: their questions about it say its data could not be read, even if it was slow only once. It comes back by itself.
  - When EPMS hangs, two OA rule cards (the reminder and the email settings, which are EPMS settings) take up to 3 s longer each, then are said without those settings.
- **dev4:** `.env` has three new lines (`ASSISTANT_ANSWERS_ENABLED=true`, `ASSISTANT_API_URL=…`, a comment), forwarding is on there, seven images were rebuilt. Other dev stacks: after a merge, `docker compose up` also starts assistant-api (no host port); the switches stay off.

## 8. Problems found on the way, not fixed

They were there before the split. Everything worth reporting is on the tracker; the rest is already recorded in the PRDs or was checked and needs nothing.

Please look first at:
- **PORTAL.md PO-03 (already a PRD defect, not on the tracker):** `GET /config` returns the SMTP password to any signed-in user (code reading; still so on 24/11).
- **ISS-0291 (medium):** finance-api and approval-api accept refresh and MFA-challenge tokens as sign-in (confirmed on the test site images).
- ISS-0288: a linked record's view permission is not checked (fixed on dev/cassie after the split).

On the tracker: ISS-0277, 0279, 0280, 0281, 0282, 0283, 0284, 0285, 0286, 0287, 0288, 0289, 0290, 0291. Developers fixing 0280, 0282 or 0283 (page row scopes) should retest the Assistant too: it uses the same scopes.

Questions: Cassie
