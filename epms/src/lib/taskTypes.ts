import { financeHandoffHref, vmsHandoffHref } from './api'
import { labelOf } from '@uniops/shell'
// Sales tasks open the Sales frontend (P8).
import { salesHandoffHref } from './api'

// ─── Task types ────────────────────────────────────────────────────────────────
//
// Source of truth for task-type display labels and navigation, shared by the Task
// Inbox page and the dashboard mini-inbox.
//
// TASK_TYPE_LABELS is the FULL catalog: it labels every task type the backend
// engine can emit (procurement lifecycle + GR steps + revisions + budget plan),
// so grouped inbox headers always render a clean label. Keep it in lockstep with
// the backend and with the wider `TaskType` union in `services/tasks.ts`.
//
// ALL_TASK_TYPES is the narrower legacy subset (the original 11 procurement types)
// used only where a curated ordered list is needed. It is NOT exhaustive — do not
// build a "show every type" control off it; iterate TASK_TYPE_LABELS keys instead.

export const ALL_TASK_TYPES = [
  'create_pr',
  'create_po',
  'create_pa',
  'create_prepayment_pa',
  'approve_pr',
  'approve_po',
  'approve_pa',
  'place_order',
  'confirm_settlement',
  'review_match',
  'match_invoice',
  'resolve_exception',
] as const

export type TaskType = (typeof ALL_TASK_TYPES)[number]

export const TASK_TYPE_LABELS: Record<string, string> = {
  create_pr: 'Create Purchase Request',
  create_po: 'Create Purchase Order',
  create_pa: 'Create Payment Application',
  create_prepayment_pa: 'Create Prepayment PA',
  approve_pr: 'Approve Purchase Request',
  approve_po: 'Approve Purchase Order',
  approve_pa: 'Approve Payment Application',
  place_order: 'Place Order',
  confirm_settlement: 'Confirm Settlement',
  review_match: 'Confirm Invoice Match',
  match_invoice: 'Match Invoice',
  resolve_exception: 'Resolve Match Exception',
  // house_account 发票 match 后还没挂凭证,派给协议 owner(epms-api crud/attach_receipts_task.py)
  attach_receipts: 'Attach Invoice Receipts',
  process_pa: 'Process Payment Application',
  approve_agr: 'Approve Agreement',
  revise_agr: 'Revise Agreement',
  confirm_period: 'Confirm Service Period',
  // 缺票逾期扫描签出的催票任务(app/tasks/agreement_overdue.py)
  chase_agreement_invoice: 'Chase Missing Invoice',
  // 发票驱动 / 完成日驱动的收货确认(api/v1/invoices.py、tasks/service_gr_due.py)
  // —— 一直是后端会发、这里却没有标签的类型,补上。
  confirm_receipt: 'Confirm Goods Receipt',
  // VMS 派发的任务(vms-api/app/services/visit_tasks.py)
  check_out_visitor: 'Check Out Visitor',
  prepare_ppe: 'Prepare PPE',
  revise_pr: 'Revise Purchase Request',
  revise_po: 'Revise Purchase Order',
  revise_pa: 'Revise Payment Application',
  acknowledge_gr: 'Acknowledge Goods Receipt',
  collect_goods: 'Collect Goods',
  confirm_service_gr: 'Confirm Service Receipt',
  gr_damage_report: 'Report Goods Damage',
  approve_budget_plan: 'Approve Budget Plan',
  revise_budget_plan: 'Revise Budget Plan',
  // PO sign-off (NC imports) — approval-api's posign action key.
  sign_po: 'Sign Purchase Order',
  revise_po_signoff: 'Revise PO Sign-off',
  // NC purchase sync could not import something (epms-api
  // services/nc_purchase_sync/error_tasks.py). Admin-only.
  import_erp_vendor: 'Import ERP Vendor',
  resolve_nc_sync_error: 'Resolve NC Sync Error',
  // Posted NC voucher lines whose dimensions keep them out of the Budget
  // Dashboard (finance-api services/jv_validation_tasks.py). Admin-only, one
  // standing task that closes itself when the findings clear.
  resolve_jv_validation: 'Resolve JV Validation Findings',
  // An invoice number NC has on more than one payable (finance-api
  // services/ap_duplicate_invoice_tasks.py). ap_clerk, one standing task that
  // closes itself when nothing unreviewed is left.
  resolve_ap_duplicate_invoice: 'Resolve Duplicate NC Invoices',
  // A prepaid order invoiced in full (finance-api services/ap_prepayment.py).
  // ap_clerk, one task per order; closes itself once nothing is left to check.
  resolve_ap_prepayment: 'Check Prepaid Order Invoices',
  // Sales (sales-api, document_type 'sales'): one task per problem, closed by
  // sales-api when the problem clears. The list is sales-api's
  // app/domain/notifications.py EVENT_TYPES, plus its rules' test notification.
  sales_unreadable_file: 'Sales: Unreadable inbound file',
  sales_sftp_fetch_failed: 'Sales: SFTP fetch failed',
  sales_sftp_auth_failed: 'Sales: SFTP authentication failed',
  sales_file_not_stored: 'Sales: Inbound file not stored',
  sales_shopify_fetch_failed: 'Sales: Shopify fetch failed',
  sales_shopify_auth_failed: 'Sales: Shopify authentication failed',
  sales_amazon_fetch_failed: 'Sales: Amazon fetch failed',
  sales_amazon_auth_failed: 'Sales: Amazon authentication failed',
  sales_order_file_bad: 'Sales: Order file could not be read',
  sales_order_review: 'Sales: Order needs review (unmapped item, unit, partner, DC, address)',
  sales_order_archived: 'Sales: Paid order archived in Shopify before its 940',
  sales_changed_after_940: 'Sales: Order changed after its 940',
  sales_940_failed: 'Sales: 940 failed',
  sales_940_rejected: 'Sales: 940 rejected by the warehouse (997)',
  sales_940_timeout: 'Sales: No 997 for a 940 (ACK timeout)',
  sales_997_unmatched: 'Sales: 997 matches no file',
  sales_send_refused: 'Sales: A send was refused by the write guard',
  sales_945_validation: 'Sales: 945 validation check',
  sales_short_shipment: 'Sales: Short shipment',
  sales_second_945: 'Sales: A second, different 945',
  sales_945_no_order: 'Sales: 945 with no order',
  sales_945_line: 'Sales: 945 line matches no order line',
  sales_shopify_write: 'Sales: Shopify write-back failed',
  sales_invoice_hold: 'Sales: Invoice on hold',
  sales_invoice_failed: 'Sales: Invoice not sent',
  sales_order_return: 'Sales: Return or cancellation after shipment',
  sales_cancel_after_940: 'Sales: Cancelled at source after the 940',
  sales_transfer_failed: 'Sales: Transfer 943 failed',
  sales_943_rejected: 'Sales: 943 rejected by the warehouse (997)',
  sales_943_timeout: 'Sales: No 997 for a 943 (ACK timeout)',
  sales_transfer_discrepancy: 'Sales: Transfer discrepancy',
  sales_partial_receipt: 'Sales: Transfer partially received',
  sales_second_944: 'Sales: A second, different 944',
  sales_944_no_transfer: 'Sales: 944 with no transfer',
  sales_partner_no_abbrev: 'Sales: Partner without an abbreviation',
  sales_test: 'Sales: Test notification',
}

// ─── Retitled tasks ────────────────────────────────────────────────────────────
//
// A few tasks change meaning after they are raised, and epms-api says so in the
// task's title, not its type (api/v1/invoices.py): a resolve_exception task
// whose credit note was requested becomes "Awaiting Credit Note — INV-…"
// (INV-3WM-005, ISS-0230), and the match_invoice task a matcher gets back when
// AP rejects a delegated match is "Re-match Invoice — INV-…" (INV-MATCH-009,
// ISS-0259). The inbox cards label by type, so both read like a fresh task;
// for these the card shows the title, and the description (the credit-note
// instructions / AP's rejection note) under it.
//
// The prefix is compared without regard to case: tasks raised before titles
// took one pattern (ISS-0272: "Label — number") keep their old sentence-case
// titles ("Awaiting credit note — INV-…", "Re-match invoice INV-…").
const RETITLED_PREFIX: Record<string, string> = {
  resolve_exception: 'Awaiting Credit Note',
  match_invoice: 'Re-match',
  // A service GR's first task is raised as acknowledge_gr but is done with
  // Confirm Service Completion, and crud/gr.py _create_ack_task titles it so
  // (ISS-0179).
  acknowledge_gr: 'Confirm Service Completion',
}

// Which inbox group a task goes in: its type, except a service GR's
// acknowledge_gr task, which is a service confirmation (PRD §3.7.1:
// acknowledge_gr is for physical GRs) and is grouped with confirm_service_gr
// (ISS-0179). Portal's home inbox and the assistant (guide_view
// inbox_group_type) group the same way.
export function taskGroupType(task: { type: string; title?: string | null }): string {
  return task.type === 'acknowledge_gr' && isRetitledTask(task) ? 'confirm_service_gr' : task.type
}

// Task types whose stored description is what the person needs to act and is
// shown on the card: where to collect the goods (PRD 3.13.4, ISS-0400).
// Portal Home keeps the same list (portal PortalHome.tsx EPMS_DESCRIPTION_IN_ROW).
const DESCRIPTION_IN_CARD = new Set(['collect_goods'])

/** The card shows the task's description under its title. */
export function showsTaskDescription(task: { type: string; title?: string | null }): boolean {
  return DESCRIPTION_IN_CARD.has(task.type) || isRetitledTask(task)
}

export function isRetitledTask(task: { type: string; title?: string | null }): boolean {
  const prefix = RETITLED_PREFIX[task.type]
  return !!prefix && !!task.title && task.title.toLowerCase().startsWith(prefix.toLowerCase())
}

/** Card heading: the type label, or the title of a retitled task. */
export function taskCardLabel(task: { type: string; title?: string | null }): string {
  if (isRetitledTask(task)) return task.title as string
  return labelOf(TASK_TYPE_LABELS, task.type)
}

// ─── Which tasks EPMS shows ────────────────────────────────────────────────────
//
// `tasks` is ONE table shared by every module (EPMS, the approval engine on
// behalf of OA claims / travel applications / budget plans / visits, Finance,
// VMS), and epms-api's GET /tasks returns all of a user's rows. Only Portal's
// home inbox aggregates every module; EPMS's own Task Inbox — the page, the
// header bell and the dashboard list — shows the work done in EPMS (PRD EPMS
// §3.7.1). The other modules each have their own inbox.
//
// An ALLOW-list on purpose. This used to be a deny-list (VMS + pa_dir), so
// every module that later started writing tasks leaked in by default: OA's
// approve_tra / approve_exp / approve_trv / approve_mil landed in a Finance
// Manager's EPMS inbox with no label and a dead "/<uuid>" link. A new EPMS
// document type must be added here deliberately.
//
// nc_sync is EPMS's: the NC purchase-order sync (Import ERP Vendor → /vendors).
// pa_dir is NOT: EPMS Direct PAs carry document_type 'pa'; 'pa_dir' rows are
// OA's retired Direct PA.
export const EPMS_INBOX_DOC_TYPES: ReadonlySet<string> = new Set([
  'pr', 'po', 'gr', 'invoice', 'pa', 'agr', 'posign', 'nc_sync',
])

// Doc types EPMS PAGES read tasks for, which is the inbox set plus budget_plan:
// Finance's Budget Plan page embeds EPMS's plan editor (finance EpmsEmbed), and
// that editor shows Approve / Return / Reject only while the user holds an open
// approve_budget_plan task. Budget is a Finance module, so its tasks stay off
// the EPMS inbox surfaces (isEpmsInboxTask) but must reach that page.
export const EPMS_PAGE_DOC_TYPES: ReadonlySet<string> = new Set([
  ...EPMS_INBOX_DOC_TYPES, 'budget_plan',
])

export function isEpmsInboxTask(task: { document_type: string }): boolean {
  return EPMS_INBOX_DOC_TYPES.has(task.document_type.toLowerCase())
}

// The marker approval-api writes at the head of the description of an
// over-budget pre-approval task (engine._create_approve_task, OBG-002):
// "⚠️ OVER-BUDGET PRE-APPROVAL — PR amount: …\nJustification: …".
const OVER_BUDGET_MARKER = 'OVER-BUDGET PRE-APPROVAL'

/** For an over-budget pre-approval task, the requester's justification
 *  ('' when none was given); null for every other task. The engine puts no
 *  structured flag on the task, only this description (ISS-0126). */
export function overBudgetJustification(
  task: { type: string; description?: string | null },
): string | null {
  if (task.type !== 'approve_pr' || !task.description?.includes(OVER_BUDGET_MARKER)) return null
  // Everything after the label: a justification may run over several lines.
  const at = task.description.indexOf('Justification:')
  const text = at < 0 ? '' : task.description.slice(at + 'Justification:'.length).trim()
  return text === '(no justification provided)' ? '' : text
}

// Portal origin — NC sync errors that are not a missing vendor are resolved in
// Portal's Admin Panel (EPMS has no NC sync page of its own).
const PORTAL_URL = (import.meta.env.VITE_PORTAL_URL as string | undefined) || 'http://localhost:5174'

// ─── Navigation ────────────────────────────────────────────────────────────────

// document_type → detail-page route prefix.
const HREF_MAP: Record<string, string> = {
  pr: '/pr',
  po: '/po',
  gr: '/gr',
  invoice: '/invoices',
  pa: '/pa',
  agr: '/agreements',
  // PO sign-off tasks carry document_type 'posign' but anchor on the PO. Miss
  // this and the fallback below yields a bare "/<uuid>" — the same dead card
  // the vms_* branch above was added to fix.
  posign: '/po',
}

// A task carries a type plus the document it anchors on. Accept the minimal shape
// so this resolver works with the raw ApiTask as well as any mapped view model.
export interface TaskHrefInput {
  type: string
  document_type: string
  document_id: string
  /** Sales tasks: the problem key (SALES:<event>:<entity>) the Sales page resolves. */
  document_number?: string
}

/**
 * Resolve the destination for a task card. Replaces the divergent per-surface
 * logic that previously lived in the inbox page and the dashboard.
 */
export function taskHref(task: TaskHrefInput): string {
  const docType = task.document_type.toLowerCase()

  // Budget Plans live in the Finance module — open them there via a full-page
  // handoff (absolute URL), not an in-app EPMS route.
  if (docType === 'budget_plan') {
    return financeHandoffHref(`/budget/plans/${task.document_id}`)
  }

  // VMS-owned docs. vms-api writes into the shared `tasks` table (visit
  // check-out / PPE prep from services/visit_tasks.py, training + PPE
  // compliance from services/compliance.py), so they reach this inbox — but
  // EPMS has no page for any of them. Without this branch HREF_MAP missed
  // every vms_* type and the fallback produced a bare "/<uuid>", i.e. a dead
  // link on the card. document_id is the VISITOR id for the two compliance
  // types (→ their compliance page) and the VISIT id for everything else,
  // matching Portal's vmsDeeplinkPath and VMS's own TaskInboxPage.
  if (docType === 'vms_train' || docType === 'vms_ppe') {
    return vmsHandoffHref(`/visitor/${task.document_id}/compliance`)
  }
  if (docType.startsWith('vms_')) {
    return vmsHandoffHref(`/${task.document_id}`)
  }

  // NC purchase-sync errors. Their subject is an NC order that is NOT in EPMS,
  // so there is no document to open — the destination is where the error gets
  // FIXED: the vendor registry for a missing ERP supplier, Portal's NC Purchase
  // Sync panel for everything else. document_id is the sync run, not a document.
  if (docType === 'nc_sync') {
    return task.type === 'import_erp_vendor'
      ? '/vendors'
      : `${PORTAL_URL}/admin?section=nc_sync`
  }

  // JV validation findings are voucher LINES, not a document — the destination
  // is the Finance page that lists them. document_id is the sync run that
  // reported them, so it cannot be part of the path.
  if (docType === 'jv_validation') {
    return financeHandoffHref('/finance/jv-validation')
  }
  // Same shape: the subject is a set of NC payables, document_id is the AP
  // sync run.
  if (docType === 'ap_duplicate_invoice') {
    return financeHandoffHref('/finance/ap-duplicate-invoices')
  }
  // document_id is the PO, but the work is on the Accounts Payable list.
  if (docType === 'ap_prepayment') {
    return financeHandoffHref('/finance/ap')
  }

  // Sales tasks (sales-api). document_id is a key-derived UUID, not a record:
  // the problem key in document_number goes to the Sales page /inbox/<key>,
  // which opens the order, transfer, file or connection the task is about.
  if (docType === 'sales') {
    return salesHandoffHref(`/inbox/${encodeURIComponent(task.document_number ?? '')}`)
  }

  // Both create_pa and create_prepayment_pa anchor on the PO and open the PA
  // create page pre-filled from it (the /pa/create and /pa/new routes are the
  // same PaCreatePage).
  if (task.type === 'create_pa' || task.type === 'create_prepayment_pa') {
    return `/pa/create?poId=${task.document_id}`
  }

  // confirm_receipt anchors on the PO and opens New GR pre-filled with it
  // (GR-L-002) — the same link its email carries (notification._task_link).
  if (task.type === 'confirm_receipt') {
    return `/gr/new?poId=${task.document_id}`
  }

  return `${HREF_MAP[docType] ?? '/'}/${task.document_id}`
}
